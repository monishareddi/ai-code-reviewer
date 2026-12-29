from dataclasses import dataclass, field
from typing import Protocol

from app.context.chunks import Chunk
from app.review.schema import ReviewComment


@dataclass
class ReviewStats:
    total: int = 0
    completed: int = 0
    failed: int = 0
    skipped: int = 0
    comments: int = 0
    avg_duration_ms: float | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    by_severity: dict[str, int] = field(default_factory=dict)
    installations: int = 0


class Store(Protocol):
    def upsert_installation(self, installation_id: int, account: str | None, active: bool) -> None: ...

    def start_review(
        self, job_key: str, repo: str, pr_number: int, head_sha: str, installation_id: int
    ) -> int | None: ...

    def finish_review(
        self,
        review_id: int,
        *,
        status: str,
        duration_ms: int,
        files_reviewed: int,
        files_skipped: int,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        model: str,
        context_chunks: int,
        summary: str,
        comments: list[ReviewComment],
    ) -> None: ...

    def fail_review(self, review_id: int, error: str) -> None: ...

    def stats(self) -> ReviewStats: ...

    def recent_reviews(self, limit: int = 20) -> list[dict]: ...

    def get_index_ref(self, repo: str) -> str | None: ...

    def replace_chunks(self, repo: str, ref: str, chunks: list[Chunk]) -> None: ...

    def find_chunks_by_symbols(self, repo: str, symbols: list[str], limit: int = 20) -> list[Chunk]: ...

    def search_chunks(self, repo: str, embedding: list[float], limit: int = 5) -> list[Chunk]: ...
