import logging
from dataclasses import dataclass, field

from app.context.chunks import Chunk
from app.llm.base import LLM
from app.review.diff import FilePatch, render_numbered
from app.review.prompt import SYSTEM_PROMPT, build_prompt
from app.review.schema import ReviewComment, parse_llm_json
from app.review.validate import validate_comments

log = logging.getLogger(__name__)


class ReviewError(RuntimeError):
    pass


@dataclass
class ReviewResult:
    summary: str
    comments: list[ReviewComment]
    dropped: list = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    llm_calls: int = 0
    errors: list[str] = field(default_factory=list)


def make_batches(files: list[FilePatch], batch_chars: int) -> list[list[FilePatch]]:
    batches: list[list[FilePatch]] = []
    current: list[FilePatch] = []
    size = 0
    for f in files:
        n = len(render_numbered(f))
        if current and size + n > batch_chars:
            batches.append(current)
            current, size = [], 0
        current.append(f)
        size += n
    if current:
        batches.append(current)
    return batches


def review_files(
    files: list[FilePatch],
    context: list[Chunk],
    llm: LLM,
    max_comments: int = 10,
    batch_chars: int = 30000,
) -> ReviewResult:
    result = ReviewResult(summary="", comments=[])
    raw_comments: list = []
    summaries: list[str] = []
    batches = make_batches(files, batch_chars)

    for batch in batches:
        completion = llm.complete(SYSTEM_PROMPT, build_prompt(batch, context))
        result.llm_calls += 1
        result.input_tokens += completion.input_tokens
        result.output_tokens += completion.output_tokens
        try:
            data = parse_llm_json(completion.text)
        except ValueError as e:
            log.warning("could not parse model output: %s", e)
            result.errors.append(str(e))
            continue
        raw_comments.extend(data.get("comments") or [])
        if isinstance(data.get("summary"), str) and data["summary"].strip():
            summaries.append(data["summary"].strip())

    if batches and len(result.errors) == len(batches):
        raise ReviewError(f"model returned unusable output: {result.errors[0]}")

    by_path = {f.path: f for f in files}
    result.comments, result.dropped = validate_comments(raw_comments, by_path, max_comments)
    for item, reason in result.dropped:
        log.info("dropped comment (%s): %s", reason, str(item)[:200])
    result.summary = " ".join(summaries)
    return result
