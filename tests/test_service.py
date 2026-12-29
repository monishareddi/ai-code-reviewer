import json

import httpx
import pytest

from app.config import Settings
from app.context.indexer import RepoIndexer
from app.context.retriever import ContextRetriever
from app.github.client import GitHubClient
from app.review.service import ReviewService, estimate_cost
from app.store import MemoryStore
from app.webhooks import ReviewRequest
from tests.fakes import FakeLLM, github_api
from tests.test_context import PY_SOURCE, make_tarball

REQ = ReviewRequest(installation_id=1, repo="monisha/shop", pr_number=7, head_sha="abc123")

BUG = {
    "summary": "Refactors the total.",
    "comments": [
        {"file": "shop/stats.py", "line": 5, "severity": "bug",
         "message": "Divides by zero when orders is empty.", "suggested_fix": "    return total / len(orders) if orders else 0"},
        {"file": "shop/stats.py", "line": 40, "severity": "bug", "message": "Hallucinated line."},
    ],
}


def make_service(llm=None, store=None, with_context=False, **api):
    handler, calls = github_api(tarball=make_tarball({"shop/db.py": PY_SOURCE}), **api)
    gh = GitHubClient("t", http=httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler)))
    store = store or MemoryStore()
    settings = Settings(llm_input_cost_per_mtok=3.0, llm_output_cost_per_mtok=15.0)
    kwargs = {}
    if with_context:
        kwargs = {"retriever": ContextRetriever(store), "indexer": RepoIndexer(store)}
    svc = ReviewService(gh, llm or FakeLLM([BUG]), store, settings, **kwargs)
    return svc, calls, store


def posted_reviews(calls):
    return [json.loads(body) for m, p, body in calls if m == "POST" and p.endswith("/reviews")]


def test_full_review_posts_line_comments_and_records_stats():
    svc, calls, store = make_service()
    out = svc.run(REQ)
    assert out["status"] == "completed" and out["comments"] == 1

    [review] = posted_reviews(calls)
    assert review["commit_id"] == "abc123" and review["event"] == "COMMENT"
    assert "Found 1 bug." in review["body"]
    [c] = review["comments"]
    assert (c["path"], c["line"], c["side"]) == ("shop/stats.py", 5, "RIGHT")
    assert "```suggestion" in c["body"]

    s = store.stats()
    assert (s.completed, s.comments, s.input_tokens, s.output_tokens) == (1, 1, 100, 20)
    assert s.cost_usd == pytest.approx(estimate_cost(svc.settings, 100, 20))


def test_same_commit_is_not_reviewed_twice():
    svc, calls, store = make_service(llm=FakeLLM([BUG, BUG]))
    svc.run(REQ)
    assert svc.run(REQ) == {"status": "skipped", "reason": "already reviewed"}
    assert len(posted_reviews(calls)) == 1


def test_failed_review_is_recorded_and_can_be_retried():
    class Boom:
        model = "m"
        def complete(self, s, p):
            raise RuntimeError("LLM down")

    store = MemoryStore()
    svc, _, _ = make_service(llm=Boom(), store=store)
    with pytest.raises(RuntimeError):
        svc.run(REQ)
    assert store.stats().failed == 1

    svc2, calls, _ = make_service(llm=FakeLLM([BUG]), store=store)
    assert svc2.run(REQ)["status"] == "completed"
    assert store.reviews[1]["attempts"] == 2


def test_outdated_commit_and_closed_pr_are_skipped():
    svc, calls, _ = make_service(head_sha="newer")
    assert svc.run(REQ)["reason"] == "a newer commit was pushed"
    assert posted_reviews(calls) == []

    svc, calls, _ = make_service(state="closed")
    assert svc.run(REQ)["reason"] == "pull request is not open"


def test_only_skippable_files_means_no_review_posted():
    svc, calls, store = make_service(files=[{"filename": "yarn.lock", "status": "modified", "patch": "@@ -1 +1 @@\n-a\n+b"}])
    assert svc.run(REQ)["reason"] == "no reviewable changes"
    assert posted_reviews(calls) == []
    assert store.stats().skipped == 1


def test_rejected_line_comments_fall_back_to_body():
    svc, calls, _ = make_service(review_status=422)
    assert svc.run(REQ)["status"] == "completed"
    first, second = posted_reviews(calls)
    assert first["comments"] and "comments" not in second
    assert "`shop/stats.py` line 5" in second["body"]


def test_repo_context_reaches_the_prompt():
    patch = "@@ -1,2 +1,3 @@\n def average(uid):\n+    orders = get_orders(uid)\n     return sum(orders) / len(orders)"
    llm = FakeLLM([{"summary": "s", "comments": []}])
    svc, _, _ = make_service(llm=llm, with_context=True,
                             files=[{"filename": "shop/stats.py", "status": "modified", "patch": patch}])
    out = svc.run(REQ)
    assert out["context_chunks"] == 1
    prompt = llm.prompts[0][1]
    assert "### shop/db.py:4-8 (get_orders)" in prompt and "return []" in prompt


def test_context_failure_does_not_block_review():
    class BrokenIndexer:
        def ensure_index(self, gh, repo):
            raise RuntimeError("tarball too big")

    store = MemoryStore()
    svc, calls, _ = make_service(store=store)
    svc.retriever, svc.indexer = ContextRetriever(store), BrokenIndexer()
    assert svc.run(REQ)["status"] == "completed"
    assert len(posted_reviews(calls)) == 1
