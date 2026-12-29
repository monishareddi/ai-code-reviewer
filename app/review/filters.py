from pathlib import PurePosixPath

from app.review.diff import FilePatch

LOCK_FILES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock",
    "Cargo.lock", "go.sum", "composer.lock", "Gemfile.lock", "uv.lock",
}

BINARY_OR_ASSET = {
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".pdf", ".zip", ".gz", ".tar",
    ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4", ".mov", ".map", ".lock",
}

SKIP_DIRS = ("node_modules/", "vendor/", "dist/", "build/", ".next/", "__pycache__/", "third_party/")

GENERATED_MARKERS = ("_pb2.py", ".pb.go", ".generated.", "/generated/", ".min.js", ".min.css")


def skip_reason(path: str, patch_chars: int, max_chars: int) -> str | None:
    p = PurePosixPath(path)
    if p.name in LOCK_FILES:
        return "lock file"
    if p.suffix.lower() in BINARY_OR_ASSET:
        return "binary or asset"
    if any(f"/{d}" in f"/{path}" for d in SKIP_DIRS):
        return "vendored or build output"
    if any(m in path for m in GENERATED_MARKERS):
        return "generated file"
    if patch_chars > max_chars:
        return "diff too large"
    return None


def select_files(
    files: list[FilePatch], max_files: int, max_chars: int
) -> tuple[list[FilePatch], list[tuple[str, str]]]:
    kept, skipped = [], []
    for f in files:
        reason = skip_reason(f.path, len(f.patch), max_chars)
        if reason:
            skipped.append((f.path, reason))
        elif len(kept) >= max_files:
            skipped.append((f.path, "file limit reached"))
        else:
            kept.append(f)
    return kept, skipped
