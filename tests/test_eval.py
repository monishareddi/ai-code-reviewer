import pytest

from app.review.diff import render_numbered
from app.review.schema import ReviewComment
from eval import run_eval
from eval.cases import CASES, MARK
from eval.scoring import score_case, summarise
from tests.fakes import FakeLLM


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_cases_are_well_formed(case):
    fp = case.file_patch()
    assert fp.hunks, "diff is empty"
    assert MARK not in fp.patch
    if case.bug_line is not None:
        assert case.bug_line in fp.added_lines, "planted bug must be on an added line"
    assert case.needs_context == bool(case.context)
    if case.context:
        assert case.context_chunks()


def test_case_mix():
    buggy = [c for c in CASES if not c.is_clean]
    assert len(buggy) >= 15 and len(CASES) - len(buggy) >= 5
    assert len({c.id for c in CASES}) == len(CASES)


def c(line, sev="bug"):
    return ReviewComment(file="f.py", line=line, severity=sev, message="m")


def test_scoring():
    buggy = next(x for x in CASES if x.id == "off-by-one-loop")
    clean = next(x for x in CASES if x.id == "clean-rename")
    line = buggy.bug_line

    hit = score_case(buggy, [c(line + 1), c(line + 10), c(line + 10, "suggestion")])
    assert hit.caught and hit.true_positives == 1 and hit.false_positives == 1

    miss = score_case(buggy, [])
    alarm = score_case(clean, [c(1, "security")])
    quiet = score_case(clean, [c(1, "suggestion")])

    s = summarise([hit, miss, alarm, quiet])
    assert (s.buggy, s.clean, s.caught) == (2, 2, 1)
    assert s.recall == 0.5
    assert s.precision == pytest.approx(1 / 3)
    assert s.clean_false_alarms == 1

    failed = score_case(buggy, [])
    failed.error = "ConnectError: no internet"
    s2 = summarise([hit, miss, alarm, quiet, failed])
    assert (s2.buggy, s2.recall, s2.errors) == (2, 0.5, 1)


def test_runner_retries_busy_provider(monkeypatch):
    from app.llm import LLMError

    class Flaky(FakeLLM):
        calls = 0

        def complete(self, system, prompt):
            Flaky.calls += 1
            if Flaky.calls < 3:
                raise LLMError("gemini API error 503: busy")
            return super().complete(system, prompt)

    monkeypatch.setattr(run_eval, "RETRY_WAITS", [0, 0, 0])
    r = run_eval.run_case(CASES[0], Flaky(), use_context=False)
    assert r.error is None and Flaky.calls == 3 and r.input_tokens == 100

    import httpx

    class Offline(FakeLLM):
        calls = 0

        def complete(self, system, prompt):
            Offline.calls += 1
            if Offline.calls == 1:
                raise httpx.ConnectError("getaddrinfo failed")
            if Offline.calls == 2:
                raise httpx.ReadTimeout("timed out")
            return super().complete(system, prompt)

    assert run_eval.run_case(CASES[0], Offline(), use_context=False).error is None

    class Broken(FakeLLM):
        def complete(self, system, prompt):
            raise LLMError("gemini API error 400: bad key")

    r = run_eval.run_case(CASES[0], Broken(), use_context=False)
    assert "400" in r.error


def test_resume_only_reruns_failed_cases(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(run_eval, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(run_eval, "RETRY_WAITS", [])

    class DiesAfterTwo(FakeLLM):
        def __init__(self):
            super().__init__()
            self.n = 0

        def complete(self, system, prompt):
            self.n += 1
            if self.n > 2:
                raise LLMError("gemini API error 503: busy")
            return super().complete(system, prompt)

    from app.llm import LLMError

    monkeypatch.setattr(run_eval, "make_llm", lambda s: DiesAfterTwo())
    run_eval.main([])
    assert "Not scored (errors) | 19" in capsys.readouterr().out

    fresh = FakeLLM()
    monkeypatch.setattr(run_eval, "make_llm", lambda s: fresh)
    run_eval.main(["--resume"])
    out = capsys.readouterr()
    assert "Not scored" not in out.out
    assert out.err.count("(from previous run)") == 2
    assert len(fresh.prompts) == len(CASES) - 2


def test_runner_with_fake_model_that_finds_everything(monkeypatch, capsys, tmp_path):
    class Oracle(FakeLLM):
        def complete(self, system, prompt):
            for case in CASES:
                if render_numbered(case.file_patch()) in prompt:
                    comments = [] if case.is_clean else [
                        {"file": case.path, "line": case.bug_line, "severity": "bug", "message": "planted"}
                    ]
                    self.responses = [{"summary": "s", "comments": comments}]
                    break
            return super().complete(system, prompt)

    oracle = Oracle()
    monkeypatch.setattr(run_eval, "make_llm", lambda s: oracle)
    monkeypatch.setattr(run_eval, "RESULTS_DIR", tmp_path)
    run_eval.main(["--compare"])

    out = capsys.readouterr().out
    buggy = sum(not x.is_clean for x in CASES)
    assert f"| Planted bugs caught (recall) | {buggy}/{buggy} (100%) |" in out
    assert "With repo context" in out and "Without repo context" in out
    assert len(list(tmp_path.glob("*.json"))) == 1


def test_result_file_names_are_safe_on_windows():
    assert run_eval.safe_name("qwen3:8b") == "qwen3_8b"
    assert run_eval.safe_name("openai/gpt-4.1-mini") == "openai_gpt-4.1-mini"
    assert run_eval.safe_name('a<b>c"d|e?f*g') == "a_b_c_d_e_f_g"


def test_error_reason_is_printed():
    r = score_case(CASES[0], [])
    r.error = "LLMError: openai API error 404: model 'qwen3:8b' not found"
    assert run_eval.label(r).startswith("ERROR: LLMError: openai API error 404")


def test_progress_is_saved_after_every_case(monkeypatch, tmp_path):
    monkeypatch.setattr(run_eval, "RESULTS_DIR", tmp_path)

    class StopsHalfway(FakeLLM):
        n = 0

        def complete(self, system, prompt):
            StopsHalfway.n += 1
            if StopsHalfway.n == 4:
                raise KeyboardInterrupt
            return super().complete(system, prompt)

    monkeypatch.setattr(run_eval, "make_llm", lambda s: StopsHalfway())
    with pytest.raises(KeyboardInterrupt):
        run_eval.main(["--compare"])

    import json
    [saved] = tmp_path.glob("*.json")
    runs = json.loads(saved.read_text())["runs"]
    assert len(runs) == 1 and len(runs[0]["cases"]) == 3

    fresh = FakeLLM()
    monkeypatch.setattr(run_eval, "make_llm", lambda s: fresh)
    run_eval.main(["--compare", "--resume"])
    assert len(fresh.prompts) == 2 * len(CASES) - 3


def test_repeated_timeouts_give_up_after_one_retry(monkeypatch):
    import httpx

    monkeypatch.setattr(run_eval, "RETRY_WAITS", [0, 0, 0, 0])

    class Slow(FakeLLM):
        calls = 0

        def complete(self, system, prompt):
            Slow.calls += 1
            raise httpx.ReadTimeout("timed out")

    r = run_eval.run_case(CASES[0], Slow(), use_context=False)
    assert r.error.startswith("ReadTimeout") and Slow.calls == 2
