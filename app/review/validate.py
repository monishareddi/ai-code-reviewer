from pydantic import ValidationError

from app.review.diff import FilePatch
from app.review.schema import SEVERITY_RANK, ReviewComment


def validate_comments(
    raw: list, files: dict[str, FilePatch], max_comments: int
) -> tuple[list[ReviewComment], list[tuple[object, str]]]:
    kept: list[ReviewComment] = []
    dropped: list[tuple[object, str]] = []
    seen: set[tuple[str, int, str]] = set()

    for item in raw:
        try:
            c = ReviewComment.model_validate(item)
        except ValidationError:
            dropped.append((item, "invalid format"))
            continue

        fp = files.get(c.file)
        if fp is None:
            dropped.append((item, "unknown file"))
            continue
        if c.line not in fp.commentable_lines:
            dropped.append((item, "line not in diff"))
            continue

        key = (c.file, c.line, c.message.lower())
        if key in seen:
            dropped.append((item, "duplicate"))
            continue
        seen.add(key)
        kept.append(c)

    kept.sort(key=lambda c: (SEVERITY_RANK[c.severity], c.file, c.line))
    for extra in kept[max_comments:]:
        dropped.append((extra.model_dump(), "over limit"))
    return kept[:max_comments], dropped
