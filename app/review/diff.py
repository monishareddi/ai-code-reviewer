import re
from dataclasses import dataclass, field

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


@dataclass
class DiffLine:
    kind: str
    text: str
    new_line: int | None
    old_line: int | None


@dataclass
class Hunk:
    header: str
    lines: list[DiffLine] = field(default_factory=list)


@dataclass
class FilePatch:
    path: str
    status: str
    patch: str
    hunks: list[Hunk] = field(default_factory=list)

    def __post_init__(self):
        if not self.hunks and self.patch:
            self.hunks = parse_patch(self.patch)

    @property
    def commentable_lines(self) -> set[int]:
        return {l.new_line for h in self.hunks for l in h.lines if l.new_line is not None}

    @property
    def added_lines(self) -> set[int]:
        return {l.new_line for h in self.hunks for l in h.lines if l.kind == "+"}

    def added_text(self) -> str:
        return "\n".join(l.text for h in self.hunks for l in h.lines if l.kind == "+")


def parse_patch(patch: str) -> list[Hunk]:
    hunks: list[Hunk] = []
    current: Hunk | None = None
    old = new = 0

    for raw in patch.splitlines():
        m = HUNK_RE.match(raw)
        if m:
            old, new = int(m.group(1)), int(m.group(3))
            current = Hunk(header=raw)
            hunks.append(current)
            continue
        if current is None or raw.startswith("\\"):
            continue

        kind, text = (raw[0], raw[1:]) if raw else (" ", "")
        if kind == "+":
            current.lines.append(DiffLine("+", text, new, None))
            new += 1
        elif kind == "-":
            current.lines.append(DiffLine("-", text, None, old))
            old += 1
        else:
            current.lines.append(DiffLine(" ", text, new, old))
            old += 1
            new += 1

    return hunks


def render_numbered(fp: FilePatch) -> str:
    out = []
    for hunk in fp.hunks:
        out.append(hunk.header)
        for line in hunk.lines:
            num = f"{line.new_line:>5}" if line.new_line is not None else "     "
            out.append(f"{num} {line.kind} {line.text}")
    return "\n".join(out)


def from_github_files(files: list[dict]) -> tuple[list[FilePatch], list[tuple[str, str]]]:
    patches, skipped = [], []
    for f in files:
        if f.get("status") == "removed":
            skipped.append((f["filename"], "deleted"))
        elif not f.get("patch"):
            skipped.append((f["filename"], "no text diff"))
        else:
            patches.append(FilePatch(f["filename"], f.get("status", "modified"), f["patch"]))
    return patches, skipped
