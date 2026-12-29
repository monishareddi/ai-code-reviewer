import fakeredis
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.jobs import RQEnqueuer, job_id_for
from app.main import app
from app.ratelimit import RateLimiter
from app.review.schema import ReviewComment
from app.store import MemoryStore, get_store
from app.webhooks import ReviewRequest

REQ = ReviewRequest(installation_id=1, repo="monisha/shop", pr_number=7, head_sha="abc123")


def test_job_ids_are_stable_and_safe():
    a, b = job_id_for(REQ.job_key), job_id_for(REQ.job_key)
    assert a == b and a.startswith("review-") and "/" not in a and "#" not in a
    assert job_id_for("other") != a


def test_rq_enqueuer_queues_once_per_commit():
    r = fakeredis.FakeRedis()
    enq = RQEnqueuer(r, "reviews")
    first = enq.enqueue_review(REQ)
    second = enq.enqueue_review(REQ)
    assert first == second

    from rq import Queue
    q = Queue("reviews", connection=r)
    assert q.count == 1
    job = q.jobs[0]
    assert job.func_name == "app.worker.run_review"
    assert job.args[0]["repo"] == "monisha/shop"
    assert job.retries_left == 3


def test_rate_limiter_window():
    r = fakeredis.FakeRedis()
    rl = RateLimiter(r, limit=2)
    assert [rl.allow("x") for _ in range(3)] == [True, True, False]
    assert rl.allow("y")
    assert RateLimiter(r, limit=0).allow("x")


@pytest.fixture
def dash():
    store = MemoryStore()
    rid = store.start_review(REQ.job_key, REQ.repo, REQ.pr_number, REQ.head_sha, 1)
    store.finish_review(
        rid, status="completed", duration_ms=4200, files_reviewed=2, files_skipped=1,
        input_tokens=1000, output_tokens=200, cost_usd=0.006, model="m", context_chunks=3, summary="s",
        comments=[ReviewComment(file="a.py", line=1, severity="bug", message="x")],
    )
    store.start_review("evil/<script>#1@zzz", "evil/<script>", 1, "zzz", 1)
    app.dependency_overrides[get_store] = lambda: store
    yield store
    app.dependency_overrides.clear()


def test_dashboard_shows_stats_and_escapes_html(dash):
    app.dependency_overrides[get_settings] = lambda: Settings(dashboard_token="")
    html = TestClient(app).get("/dashboard").text
    assert "reviews completed" in html and "monisha/shop #7" in html
    assert "4.2s" in html and "$0.0060" in html
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_stats_api(dash):
    app.dependency_overrides[get_settings] = lambda: Settings(dashboard_token="")
    data = TestClient(app).get("/api/stats").json()
    assert data["stats"]["completed"] == 1 and data["stats"]["by_severity"] == {"bug": 1}
    assert len(data["recent"]) == 2


def test_dashboard_token(dash):
    app.dependency_overrides[get_settings] = lambda: Settings(dashboard_token="s3cret")
    c = TestClient(app)
    assert c.get("/dashboard").status_code == 401
    assert c.get("/dashboard?token=wrong").status_code == 401
    assert c.get("/dashboard?token=s3cret").status_code == 200
    assert c.get("/api/stats", headers={"X-Dashboard-Token": "s3cret"}).status_code == 200
