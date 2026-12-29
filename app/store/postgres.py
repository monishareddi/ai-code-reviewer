import logging
import threading
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from app.context.chunks import Chunk
from app.store.base import ReviewStats

log = logging.getLogger(__name__)

SCHEMA = (Path(__file__).parent / "schema.sql").read_text()


def vector_literal(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.7g}" for v in values) + "]"


class PostgresStore:
    def __init__(self, dsn: str):
        self.dsn = dsn
        self.vector_enabled = False
        self._ready = False
        self._lock = threading.Lock()

    def _connect(self) -> psycopg.Connection:
        self._ensure_schema()
        return psycopg.connect(self.dsn, row_factory=dict_row)

    def _ensure_schema(self):
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            with psycopg.connect(self.dsn, autocommit=True) as conn:
                conn.execute(SCHEMA)
                try:
                    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
                    conn.execute("ALTER TABLE code_chunks ADD COLUMN IF NOT EXISTS embedding vector")
                    self.vector_enabled = True
                except psycopg.Error as e:
                    log.warning("pgvector not available, embedding search disabled: %s", e)
            self._ready = True

    def upsert_installation(self, installation_id, account, active):
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO installations (id, account, active) VALUES (%s, %s, %s)
                   ON CONFLICT (id) DO UPDATE SET account = EXCLUDED.account,
                   active = EXCLUDED.active, updated_at = now()""",
                (installation_id, account, active),
            )

    def start_review(self, job_key, repo, pr_number, head_sha, installation_id):
        with self._connect() as conn:
            row = conn.execute(
                """INSERT INTO reviews (job_key, repo, pr_number, head_sha, installation_id, status)
                   VALUES (%s, %s, %s, %s, %s, 'running')
                   ON CONFLICT (job_key) DO UPDATE
                   SET status = 'running', attempts = reviews.attempts + 1, started_at = now(), error = NULL
                   WHERE reviews.status = 'failed'
                      OR (reviews.status = 'running' AND reviews.started_at < now() - interval '15 minutes')
                   RETURNING id""",
                (job_key, repo, pr_number, head_sha, installation_id),
            ).fetchone()
            return row["id"] if row else None

    def finish_review(self, review_id, *, comments, **f):
        with self._connect() as conn:
            conn.execute(
                """UPDATE reviews SET status = %s, finished_at = now(), duration_ms = %s,
                   files_reviewed = %s, files_skipped = %s, input_tokens = %s, output_tokens = %s,
                   cost_usd = %s, model = %s, context_chunks = %s, summary = %s
                   WHERE id = %s""",
                (
                    f["status"], f["duration_ms"], f["files_reviewed"], f["files_skipped"],
                    f["input_tokens"], f["output_tokens"], f["cost_usd"], f["model"],
                    f["context_chunks"], f["summary"], review_id,
                ),
            )
            conn.execute("DELETE FROM review_comments WHERE review_id = %s", (review_id,))
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO review_comments (review_id, file, line, severity, message) VALUES (%s, %s, %s, %s, %s)",
                    [(review_id, c.file, c.line, c.severity, c.message) for c in comments],
                )

    def fail_review(self, review_id, error):
        with self._connect() as conn:
            conn.execute(
                "UPDATE reviews SET status = 'failed', error = %s, finished_at = now() WHERE id = %s",
                (error, review_id),
            )

    def stats(self) -> ReviewStats:
        with self._connect() as conn:
            r = conn.execute(
                """SELECT count(*) AS total,
                          count(*) FILTER (WHERE status = 'completed') AS completed,
                          count(*) FILTER (WHERE status = 'failed') AS failed,
                          count(*) FILTER (WHERE status = 'skipped') AS skipped,
                          avg(duration_ms) FILTER (WHERE status = 'completed') AS avg_ms,
                          coalesce(sum(input_tokens), 0) AS input_tokens,
                          coalesce(sum(output_tokens), 0) AS output_tokens,
                          coalesce(sum(cost_usd), 0) AS cost
                   FROM reviews"""
            ).fetchone()
            sev = conn.execute("SELECT severity, count(*) AS n FROM review_comments GROUP BY severity").fetchall()
            inst = conn.execute("SELECT count(*) AS n FROM installations WHERE active").fetchone()
        by_sev = {s["severity"]: s["n"] for s in sev}
        return ReviewStats(
            total=r["total"], completed=r["completed"], failed=r["failed"], skipped=r["skipped"],
            comments=sum(by_sev.values()),
            avg_duration_ms=float(r["avg_ms"]) if r["avg_ms"] is not None else None,
            input_tokens=int(r["input_tokens"]), output_tokens=int(r["output_tokens"]),
            cost_usd=float(r["cost"]), by_severity=by_sev, installations=inst["n"],
        )

    def recent_reviews(self, limit=20):
        with self._connect() as conn:
            return conn.execute(
                """SELECT r.id, r.repo, r.pr_number, r.head_sha, r.status, r.started_at, r.duration_ms,
                          r.input_tokens, r.output_tokens, r.cost_usd, r.model, r.error,
                          (SELECT count(*) FROM review_comments c WHERE c.review_id = r.id) AS comment_count
                   FROM reviews r ORDER BY r.started_at DESC LIMIT %s""",
                (limit,),
            ).fetchall()

    def get_index_ref(self, repo):
        with self._connect() as conn:
            row = conn.execute("SELECT ref FROM repo_index WHERE repo = %s", (repo,)).fetchone()
            return row["ref"] if row else None

    def replace_chunks(self, repo, ref, chunks):
        with self._connect() as conn:
            conn.execute("DELETE FROM code_chunks WHERE repo = %s", (repo,))
            with conn.cursor() as cur:
                if self.vector_enabled:
                    cur.executemany(
                        """INSERT INTO code_chunks (repo, path, start_line, end_line, symbol, content, embedding)
                           VALUES (%s, %s, %s, %s, %s, %s, %s::vector)""",
                        [
                            (repo, c.path, c.start_line, c.end_line, c.symbol, c.content,
                             vector_literal(c.embedding) if c.embedding else None)
                            for c in chunks
                        ],
                    )
                else:
                    cur.executemany(
                        """INSERT INTO code_chunks (repo, path, start_line, end_line, symbol, content)
                           VALUES (%s, %s, %s, %s, %s, %s)""",
                        [(repo, c.path, c.start_line, c.end_line, c.symbol, c.content) for c in chunks],
                    )
            conn.execute(
                """INSERT INTO repo_index (repo, ref, chunk_count) VALUES (%s, %s, %s)
                   ON CONFLICT (repo) DO UPDATE SET ref = EXCLUDED.ref,
                   chunk_count = EXCLUDED.chunk_count, indexed_at = now()""",
                (repo, ref, len(chunks)),
            )

    def find_chunks_by_symbols(self, repo, symbols, limit=20):
        if not symbols:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT path, start_line, end_line, symbol, content FROM code_chunks
                   WHERE repo = %s AND symbol = ANY(%s)
                   ORDER BY array_position(%s, symbol), path LIMIT %s""",
                (repo, symbols, symbols, limit),
            ).fetchall()
        return [Chunk(**r) for r in rows]

    def search_chunks(self, repo, embedding, limit=5):
        self._ensure_schema()
        if not self.vector_enabled:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT path, start_line, end_line, symbol, content FROM code_chunks
                   WHERE repo = %s AND embedding IS NOT NULL
                   ORDER BY embedding <=> %s::vector LIMIT %s""",
                (repo, vector_literal(embedding), limit),
            ).fetchall()
        return [Chunk(**r) for r in rows]
