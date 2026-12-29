from app.review.diff import FilePatch, from_github_files, parse_patch, render_numbered
from app.review.filters import select_files, skip_reason
from tests.fakes import PATCH


def test_hunk_line_numbers():
    [hunk] = parse_patch(PATCH)
    kinds = [(l.kind, l.new_line, l.old_line) for l in hunk.lines]
    assert kinds == [
        (" ", 1, 1),
        ("-", None, 2),
        ("+", 2, None),
        ("+", 3, None),
        ("+", 4, None),
        (" ", 5, 3),
    ]


def test_commentable_and_added_lines():
    fp = FilePatch("a.py", "modified", PATCH)
    assert fp.added_lines == {2, 3, 4}
    assert fp.commentable_lines == {1, 2, 3, 4, 5}


def test_multiple_hunks_and_no_newline_marker():
    patch = "@@ -1,2 +1,2 @@\n-a\n+b\n c\n\\ No newline at end of file\n@@ -10 +10,2 @@\n x\n+y"
    fp = FilePatch("f.txt", "modified", patch)
    assert len(fp.hunks) == 2
    assert fp.added_lines == {1, 11}


def test_render_numbered_marks_removed_lines_without_numbers():
    out = render_numbered(FilePatch("a.py", "modified", PATCH)).splitlines()
    assert out[0].startswith("@@")
    assert out[2].startswith("      - ")
    assert out[3].startswith("    2 + ")


def test_from_github_files_skips_deleted_and_binary():
    patches, skipped = from_github_files([
        {"filename": "a.py", "status": "modified", "patch": PATCH},
        {"filename": "logo.png", "status": "added"},
        {"filename": "old.py", "status": "removed", "patch": "@@ -1 +0,0 @@\n-x"},
    ])
    assert [p.path for p in patches] == ["a.py"]
    assert skipped == [("logo.png", "no text diff"), ("old.py", "deleted")]


def test_skip_reasons():
    assert skip_reason("package-lock.json", 10, 100) == "lock file"
    assert skip_reason("web/node_modules/x/index.js", 10, 100) == "vendored or build output"
    assert skip_reason("assets/app.min.js", 10, 100) == "generated file"
    assert skip_reason("img/logo.svg", 10, 100) == "binary or asset"
    assert skip_reason("src/app.py", 500, 100) == "diff too large"
    assert skip_reason("src/app.py", 10, 100) is None


def test_select_files_respects_limit():
    files = [FilePatch(f"f{i}.py", "modified", PATCH) for i in range(5)]
    kept, skipped = select_files(files, max_files=3, max_chars=10_000)
    assert len(kept) == 3
    assert [r for _, r in skipped] == ["file limit reached"] * 2
