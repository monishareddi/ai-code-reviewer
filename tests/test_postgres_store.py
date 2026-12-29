import os

import pytest

from app.context.chunks import Chunk
from app.review.schema import ReviewComment

DSN = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(not DSN, reason="set TEST_DATABASE_URL to run Postgres tests")


@pytest.fixture
def store():
    import psycopg

    from app.store.postgres import PostgresStore

    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS review_comments, reviews, installations, repo_index, code_chunks CASCADE")
    return PostgresStore(DSN)


def test_review_lifecycle(store):
    rid = store.start_review("r#1@a", "r", 1, "a", 9)
    assert rid is not None
    assert store.start_review("r#1@a", "r", 1, "a", 9) is None

    store.fail_review(rid, "boom")
    assert store.start_review("r#1@a", "r", 1, "a", 9) == rid

    store.finish_review(
        rid, status="completed", duration_ms=1500, files_reviewed=2, files_skipped=0,
        input_tokens=100, output_tokens=10, cost_usd=0.0012, model="m", context_chunks=1, summary="ok",
        comments=[
            ReviewComment(file="a.py", line=3, severity="bug", message="x"),
            ReviewComment(file="a.py", line=4, severity="suggestion", message="y"),
        ],
    )
    assert store.start_review("r#1@a", "r", 1, "a", 9) is None

    store.upsert_installation(9, "monisha", True)
    s = store.stats()
    assert (s.total, s.completed, s.comments, s.installations) == (1, 1, 2, 1)
    assert s.by_severity == {"bug": 1, "suggestion": 1}
    assert s.avg_duration_ms == 1500 and s.cost_usd == pytest.approx(0.0012)

    [recent] = store.recent_reviews()
    assert recent["comment_count"] == 2 and recent["status"] == "completed"


def test_chunks_and_symbol_lookup(store):
    assert store.get_index_ref("r") is None
    chunks = [
        Chunk("db.py", 1, 5, "get_orders", "def get_orders(): ...", embedding=[1.0, 0.0]),
        Chunk("db.py", 7, 9, "save", "def save(): ...", embedding=[0.0, 1.0]),
    ]
    store.replace_chunks("r", "sha1", chunks)
    assert store.get_index_ref("r") == "sha1"
    assert [c.symbol for c in store.find_chunks_by_symbols("r", ["save", "get_orders", "nope"])] == ["save", "get_orders"]

    store.replace_chunks("r", "sha2", chunks[:1])
    assert store.get_index_ref("r") == "sha2"
    assert store.find_chunks_by_symbols("r", ["save"]) == []

    if store.vector_enabled:
        assert [c.symbol for c in store.search_chunks("r", [0.9, 0.1], 1)] == ["get_orders"]
    else:
        assert store.search_chunks("r", [0.9, 0.1], 1) == []
