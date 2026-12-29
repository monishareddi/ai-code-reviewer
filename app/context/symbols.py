import re

from app.review.diff import FilePatch

CALL_RE = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
DEFINE_RE = re.compile(r"\b(?:def|function|func|fn|class)\s+([A-Za-z_]\w*)")

IGNORED = {
    "if", "for", "while", "switch", "return", "catch", "with", "elif", "except", "not", "and", "or",
    "print", "len", "range", "str", "int", "float", "bool", "list", "dict", "set", "tuple", "type",
    "isinstance", "super", "enumerate", "zip", "map", "filter", "sorted", "min", "max", "sum", "abs",
    "open", "repr", "any", "all", "iter", "next", "getattr", "setattr", "hasattr", "format",
    "require", "import", "typeof", "new", "function", "console", "log", "push", "append", "get",
    "join", "split", "strip", "replace", "keys", "values", "items", "then", "map", "forEach",
    "parseInt", "parseFloat", "String", "Number", "Array", "Object", "JSON", "Promise", "Error",
    "Exception", "ValueError", "TypeError", "KeyError", "RuntimeError", "self", "this",
}


def called_symbols(files: list[FilePatch], limit: int = 20) -> list[str]:
    defined: set[str] = set()
    calls: list[str] = []
    for f in files:
        added = f.added_text()
        defined.update(DEFINE_RE.findall(added))
        calls.extend(CALL_RE.findall(added))

    out: list[str] = []
    for name in calls:
        if name in IGNORED or name in defined or name in out or len(name) < 3:
            continue
        out.append(name)
        if len(out) >= limit:
            break
    return out
