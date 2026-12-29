import logging
import time

from app.config import Settings
from app.review.core import review_files
from app.review.diff import from_github_files
from app.review.filters import select_files
from app.review.render import comment_body, review_body
from app.webhooks import ReviewRequest

log = logging.getLogger(__name__)


def estimate_cost(settings: Settings, input_tokens: int, output_tokens: int) -> float:
    return (
        input_tokens * settings.llm_input_cost_per_mtok + output_tokens * settings.llm_output_cost_per_mtok
    ) / 1_000_000


class ReviewService:
    def __init__(self, gh, llm, store, settings: Settings, retriever=None, indexer=None):
        self.gh = gh
        self.llm = llm
        self.store = store
        self.settings = settings
        self.retriever = retriever
        self.indexer = indexer

    def _skip(self, review_id: int, reason: str, started: float) -> dict:
        self.store.finish_review(
            review_id, status="skipped", duration_ms=int((time.monotonic() - started) * 1000),
            files_reviewed=0, files_skipped=0, input_tokens=0, output_tokens=0, cost_usd=0.0,
            model=self.llm.model, context_chunks=0, summary=reason, comments=[],
        )
        log.info("skipped review %s: %s", review_id, reason)
        return {"status": "skipped", "reason": reason}

    def run(self, req: ReviewRequest) -> dict:
        review_id = self.store.start_review(
            req.job_key, req.repo, req.pr_number, req.head_sha, req.installation_id
        )
        if review_id is None:
            log.info("already reviewed or in progress: %s", req.job_key)
            return {"status": "skipped", "reason": "already reviewed"}

        started = time.monotonic()
        try:
            pr = self.gh.get_pull(req.repo, req.pr_number)
            if pr.get("state") != "open":
                return self._skip(review_id, "pull request is not open", started)
            if pr["head"]["sha"] != req.head_sha:
                return self._skip(review_id, "a newer commit was pushed", started)

            patches, no_diff = from_github_files(self.gh.list_pull_files(req.repo, req.pr_number))
            files, skipped = select_files(patches, self.settings.max_files, self.settings.max_file_patch_chars)
            skipped = no_diff + skipped
            if not files:
                return self._skip(review_id, "no reviewable changes", started)

            context = []
            if self.retriever:
                try:
                    if self.indexer:
                        self.indexer.ensure_index(self.gh, req.repo)
                    context = self.retriever.retrieve(req.repo, files)
                except Exception as e:
                    log.warning("context lookup failed for %s, reviewing without it: %s", req.repo, e)

            result = review_files(
                files, context, self.llm, self.settings.max_comments, self.settings.batch_chars
            )

            body = review_body(result, len(files), skipped, self.llm.model, len(context))
            comments = [
                {"path": c.file, "line": c.line, "side": "RIGHT", "body": comment_body(c)}
                for c in result.comments
            ]
            self.gh.create_review(req.repo, req.pr_number, req.head_sha, body, comments)

            duration_ms = int((time.monotonic() - started) * 1000)
            cost = estimate_cost(self.settings, result.input_tokens, result.output_tokens)
            self.store.finish_review(
                review_id, status="completed", duration_ms=duration_ms,
                files_reviewed=len(files), files_skipped=len(skipped),
                input_tokens=result.input_tokens, output_tokens=result.output_tokens,
                cost_usd=cost, model=self.llm.model, context_chunks=len(context),
                summary=result.summary, comments=result.comments,
            )
            log.info(
                "reviewed %s: %d comments, %d ms, %d+%d tokens",
                req.job_key, len(result.comments), duration_ms, result.input_tokens, result.output_tokens,
            )
            return {
                "status": "completed",
                "comments": len(result.comments),
                "files": len(files),
                "context_chunks": len(context),
                "duration_ms": duration_ms,
            }
        except Exception as e:
            self.store.fail_review(review_id, f"{type(e).__name__}: {e}"[:500])
            raise
