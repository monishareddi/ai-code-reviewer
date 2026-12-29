import math
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone

from app.context.chunks import Chunk
from app.review.schema import ReviewComment
from app.store.base import ReviewStats

STALE_AFTER = timedelta(minutes=15)


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class MemoryStore:
    def __init__(self):
        self.installations: dict[int, dict] = {}
        self.reviews: dict[int, dict] = {}
        self.by_key: dict[str, int] = {}
        self.comments: dict[int, list[ReviewComment]] = {}
        self.index_refs: dict[str, str] = {}
        self.chunks: dict[str, list[Chunk]] = {}
        self._next = 1
        self._lock = threading.Lock()

    def upsert_installation(self, installation_id, account, active):
        self.installations[installation_id] = {"account": account, "active": active}

    def start_review(self, job_key, repo, pr_number, head_sha, installation_id):
        now = datetime.now(timezone.utc)
        with self._lock:
            existing = self.by_key.get(job_key)
            if existing is not None:
                r = self.reviews[existing]
                stale = r["status"] == "running" and now - r["started_at"] > STALE_AFTER
                if r["status"] != "failed" and not stale:
                    return None
                r.update(status="running", started_at=now, error=None, attempts=r["attempts"] + 1)
                return existing

            rid = self._next
            self._next += 1
            self.reviews[rid] = {
                "id": rid, "job_key": job_key, "repo": repo, "pr_number": pr_number,
                "head_sha": head_sha, "installation_id": installation_id, "status": "running",
                "attempts": 1, "started_at": now, "error": None,
            }
            self.by_key[job_key] = rid
            return rid

    def finish_review(self, review_id, *, comments, **fields):
        self.reviews[review_id].update(fields, finished_at=datetime.now(timezone.utc))
        self.comments[review_id] = list(comments)

    def fail_review(self, review_id, error):
        self.reviews[review_id].update(status="failed", error=error, finished_at=datetime.now(timezone.utc))

    def stats(self) -> ReviewStats:
        rows = list(self.reviews.values())
        done = [r for r in rows if r["status"] == "completed"]
        all_comments = [c for cs in self.comments.values() for c in cs]
        durations = [r["duration_ms"] for r in done if r.get("duration_ms") is not None]
        return ReviewStats(
            total=len(rows),
            completed=len(done),
            failed=sum(r["status"] == "failed" for r in rows),
            skipped=sum(r["status"] == "skipped" for r in rows),
            comments=len(all_comments),
            avg_duration_ms=sum(durations) / len(durations) if durations else None,
            input_tokens=sum(r.get("input_tokens") or 0 for r in rows),
            output_tokens=sum(r.get("output_tokens") or 0 for r in rows),
            cost_usd=sum(r.get("cost_usd") or 0 for r in rows),
            by_severity=dict(Counter(c.severity for c in all_comments)),
            installations=sum(1 for i in self.installations.values() if i["active"]),
        )

    def recent_reviews(self, limit=20):
        rows = sorted(self.reviews.values(), key=lambda r: r["started_at"], reverse=True)[:limit]
        return [{**r, "comment_count": len(self.comments.get(r["id"], []))} for r in rows]

    def get_index_ref(self, repo):
        return self.index_refs.get(repo)

    def replace_chunks(self, repo, ref, chunks):
        self.chunks[repo] = list(chunks)
        self.index_refs[repo] = ref

    def find_chunks_by_symbols(self, repo, symbols, limit=20):
        wanted = set(symbols)
        hits = [c for c in self.chunks.get(repo, []) if c.symbol in wanted]
        order = {s: i for i, s in enumerate(symbols)}
        return sorted(hits, key=lambda c: order[c.symbol])[:limit]

    def search_chunks(self, repo, embedding, limit=5):
        scored = [(c, _cosine(c.embedding, embedding)) for c in self.chunks.get(repo, []) if c.embedding]
        scored.sort(key=lambda t: t[1], reverse=True)
        return [c for c, _ in scored[:limit]]
