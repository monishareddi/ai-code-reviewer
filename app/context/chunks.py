import ast
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

CODE_EXTENSIONS = {
    ".py", ".js", ".jsx", ".mjs", ".ts", ".tsx", ".java", ".go", ".rb", ".php", ".cs",
    ".c", ".h", ".cc", ".cpp", ".hpp", ".rs", ".kt", ".swift", ".scala",
}

MAX_CHUNK_LINES = 80
WINDOW = 60

DEF_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:(?:public|private|protected|static|final|override)\s+)*"
    r"(?:function\s*\*?\s*(?P<f>\w+)"
    r"|def\s+(?P<d>\w+)"
    r"|func\s+(?:\([^)]*\)\s*)?(?P<g>\w+)"
    r"|fn\s+(?P<r>\w+)"
    r"|class\s+(?P<c>\w+)"
    r"|(?:const|let|var)\s+(?P<a>\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>)"
)


@dataclass
class Chunk:
    path: str
    start_line: int
    end_line: int
    symbol: str | None
    content: str
    embedding: list[float] | None = field(default=None, repr=False)

    @property
    def digest(self) -> str:
        return hashlib.sha1(f"{self.path}:{self.content}".encode()).hexdigest()


def is_code_file(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in CODE_EXTENSIONS


def _make(path: str, lines: list[str], start: int, end: int, symbol: str | None) -> Chunk:
    end = min(end, start + MAX_CHUNK_LINES - 1)
    return Chunk(path, start, end, symbol, "\n".join(lines[start - 1 : end]))


def _python_chunks(path: str, text: str, lines: list[str]) -> list[Chunk]:
    tree = ast.parse(text)
    chunks: list[Chunk] = []

    def visit(nodes):
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start = min([node.lineno] + [d.lineno for d in node.decorator_list])
                chunks.append(_make(path, lines, start, node.end_lineno or node.lineno, node.name))
            elif isinstance(node, ast.ClassDef):
                first_def = next(
                    (n.lineno - 1 for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))),
                    node.end_lineno or node.lineno,
                )
                chunks.append(_make(path, lines, node.lineno, max(node.lineno, first_def), node.name))
                visit(node.body)

    visit(tree.body)
    return chunks


def _regex_chunks(path: str, lines: list[str]) -> list[Chunk]:
    starts: list[tuple[int, str]] = []
    for i, line in enumerate(lines, start=1):
        m = DEF_RE.match(line)
        if m:
            starts.append((i, next(v for v in m.groupdict().values() if v)))
    chunks = []
    for idx, (start, name) in enumerate(starts):
        end = starts[idx + 1][0] - 1 if idx + 1 < len(starts) else len(lines)
        chunks.append(_make(path, lines, start, end, name))
    return chunks


def _windows(path: str, lines: list[str]) -> list[Chunk]:
    return [_make(path, lines, s, min(s + WINDOW - 1, len(lines)), None) for s in range(1, len(lines) + 1, WINDOW)]


def chunk_file(path: str, text: str) -> list[Chunk]:
    lines = text.splitlines()
    if not lines:
        return []
    chunks: list[Chunk] = []
    if path.endswith(".py"):
        try:
            chunks = _python_chunks(path, text, lines)
        except SyntaxError:
            chunks = _regex_chunks(path, lines)
    else:
        chunks = _regex_chunks(path, lines)
    return [c for c in chunks if c.content.strip()] or _windows(path, lines)
