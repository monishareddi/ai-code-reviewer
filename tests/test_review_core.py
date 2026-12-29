import pytest

from app.context.chunks import Chunk
from app.review.core import ReviewError, make_batches, review_files
from app.review.diff import FilePatch
from app.review.render import comment_body, count_line, review_body
from app.review.schema import ReviewComment, parse_llm_json
from app.review.validate import validate_comments
from tests.fakes import PATCH, FakeLLM


def fp(path="shop/stats.py"):
    return FilePatch(path, "modified", PATCH)


def test_parse_plain_and_fenced_json():
    assert parse_llm_json('{"summary": "x", "comments": []}')["summary"] == "x"
    fenced = '```json\n{"summary": "y", "comments": []}\n```'
    assert parse_llm_json(fenced)["summary"] == "y"
    assert parse_llm_json('Here you go: {"comments": []} thanks')["comments"] == []


def test_parse_skips_thinking_text():
    text = '<think>The loop uses range(len(x) + 1), so {i} goes past the end.</think>\n{"summary": "s", "comments": []}'
    assert parse_llm_json(text) == {"summary": "s", "comments": []}
    unopened = 'reasoning about {braces} here</think>{"comments": []}'
    assert parse_llm_json(unopened) == {"comments": []}


@pytest.mark.parametrize("bad", ["no json here", '{"comments": "nope"}', "[1, 2]"])
def test_parse_rejects_bad_output(bad):
    with pytest.raises(ValueError):
        parse_llm_json(bad)


def test_validation_drops_bad_comments_and_sorts():
    files = {"shop/stats.py": fp()}
    raw = [
        {"file": "shop/stats.py", "line": 3, "severity": "Suggestion", "message": "tidy"},
        {"file": "shop/stats.py", "line": 5, "severity": "bug", "message": "divides by zero"},
        {"file": "shop/stats.py", "line": 99, "severity": "bug", "message": "made up line"},
        {"file": "other.py", "line": 1, "severity": "bug", "message": "wrong file"},
        {"file": "shop/stats.py", "line": 2, "severity": "critical", "message": "bad severity"},
        {"file": "shop/stats.py", "line": 2, "severity": "bug", "message": "   "},
        {"file": "shop/stats.py", "line": 5, "severity": "bug", "message": "Divides by zero"},
        "not even a dict",
    ]
    kept, dropped = validate_comments(raw, files, max_comments=10)
    assert [(c.line, c.severity) for c in kept] == [(5, "bug"), (3, "suggestion")]
    reasons = sorted(r for _, r in dropped)
    assert reasons == sorted([
        "line not in diff", "unknown file", "invalid format", "invalid format", "duplicate", "invalid format",
    ])


def test_validation_caps_comment_count_keeping_most_severe():
    files = {"shop/stats.py": fp()}
    raw = [{"file": "shop/stats.py", "line": n, "severity": s, "message": f"m{n}"}
           for n, s in [(1, "suggestion"), (2, "bug"), (3, "security"), (4, "performance")]]
    kept, dropped = validate_comments(raw, files, max_comments=2)
    assert [c.severity for c in kept] == ["security", "bug"]
    assert [r for _, r in dropped] == ["over limit", "over limit"]


def test_review_files_end_to_end_with_fake_llm():
    llm = FakeLLM([{
        "summary": "Rewrites the total as a loop.",
        "comments": [{"file": "shop/stats.py", "line": 5, "severity": "bug",
                      "message": "Crashes when orders is empty.", "suggested_fix": None}],
    }])
    ctx = [Chunk("shop/db.py", 1, 3, "get_orders", "def get_orders(uid):\n    return []")]
    result = review_files([fp()], ctx, llm)

    assert [c.line for c in result.comments] == [5]
    assert result.summary == "Rewrites the total as a loop."
    assert (result.input_tokens, result.output_tokens, result.llm_calls) == (100, 20, 1)
    system, prompt = llm.prompts[0]
    assert "Answer with JSON only" in system
    assert "    5       return total / len(orders)" in prompt
    assert "      -     total = sum(o.amount for o in orders)" in prompt
    assert "## Related code" in prompt and "get_orders" in prompt


def test_large_prs_are_split_into_batches():
    files = [fp(f"f{i}.py") for i in range(4)]
    batches = make_batches(files, batch_chars=400)
    assert len(batches) > 1
    assert sum(len(b) for b in batches) == 4

    llm = FakeLLM()
    result = review_files(files, [], llm, batch_chars=400)
    assert result.llm_calls == len(batches) == len(llm.prompts)


def test_one_bad_batch_is_tolerated_but_all_bad_raises():
    files = [fp(f"f{i}.py") for i in range(2)]
    ok = {"summary": "ok", "comments": [{"file": "f1.py", "line": 2, "severity": "bug", "message": "x"}]}
    result = review_files(files, [], FakeLLM(["garbage", ok]), batch_chars=300)
    assert len(result.comments) == 1 and len(result.errors) == 1

    with pytest.raises(ReviewError):
        review_files(files, [], FakeLLM(["garbage", "more garbage"]), batch_chars=300)


def test_comment_body_uses_github_suggestion_for_single_line_fix():
    c = ReviewComment(file="a.py", line=1, severity="bug", message="Off by one.", suggested_fix="for i in range(n):")
    assert "```suggestion\nfor i in range(n):\n```" in comment_body(c)
    multi = c.model_copy(update={"suggested_fix": "a\nb"})
    assert "```suggestion" not in comment_body(multi)


def test_count_line_and_review_body():
    mk = lambda s: ReviewComment(file="a.py", line=1, severity=s, message="m")
    assert count_line([]) == "No issues found."
    assert count_line([mk("bug")]) == "Found 1 bug."
    assert count_line([mk("suggestion"), mk("bug"), mk("bug"), mk("security")]) == \
        "Found 1 security issue, 2 bugs and 1 suggestion."

    from app.review.core import ReviewResult
    dropped = [({}, "line not in diff"), ({}, "line not in diff"), ({}, "duplicate")]
    body = review_body(ReviewResult("Summary here.", [mk("bug")], dropped=dropped, input_tokens=10, output_tokens=2),
                       3, [("yarn.lock", "lock file")], "fake-model", 2)
    assert "Found 1 bug." in body and "Summary here." in body
    assert "`yarn.lock` (lock file)" in body and "Files reviewed: 3" in body
    assert "Comments removed by checks: 3 (2 line not in diff, 1 duplicate)" in body
