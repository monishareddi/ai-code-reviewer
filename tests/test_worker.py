import fakeredis
import httpx
from rq import Queue, SimpleWorker

import app.worker as worker
from app.config import Settings
from app.github.client import GitHubClient
from app.jobs import RQEnqueuer
from app.review.service import ReviewService
from app.store import MemoryStore
from app.webhooks import ReviewRequest
from tests.fakes import FakeLLM, github_api
from tests.test_service import BUG


def test_queued_job_runs_through_rq_worker(monkeypatch):
    handler, calls = github_api()
    store = MemoryStore()

    def build_service(installation_id):
        gh = GitHubClient("t", http=httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler)))
        return ReviewService(gh, FakeLLM([BUG]), store, Settings())

    monkeypatch.setattr(worker, "build_service", build_service)

    r = fakeredis.FakeRedis()
    req = ReviewRequest(installation_id=1, repo="monisha/shop", pr_number=7, head_sha="abc123")
    job_id = RQEnqueuer(r, "reviews").enqueue_review(req)

    SimpleWorker([Queue("reviews", connection=r)], connection=r).work(burst=True)

    job = Queue("reviews", connection=r).fetch_job(job_id)
    assert job.get_status() == "finished"
    assert job.return_value()["status"] == "completed"
    assert store.stats().completed == 1
    assert any(m == "POST" and p.endswith("/reviews") for m, p, _ in calls)
