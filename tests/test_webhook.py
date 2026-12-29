import json
import uuid

import fakeredis
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.dedupe import RedisDedupeStore, get_dedupe_store
from app.github.signature import compute_signature, is_valid_signature
from app.jobs import get_enqueuer
from app.main import app
from app.ratelimit import RateLimiter, get_rate_limiter
from app.store import MemoryStore, get_store
from tests.fakes import FakeEnqueuer

SECRET = "test-secret"


@pytest.fixture
def env():
    r = fakeredis.FakeRedis()
    state = {
        "enqueuer": FakeEnqueuer(),
        "store": MemoryStore(),
        "limiter": RateLimiter(r, limit=100),
    }
    dedupe = RedisDedupeStore(r)
    app.dependency_overrides[get_settings] = lambda: Settings(github_webhook_secret=SECRET)
    app.dependency_overrides[get_dedupe_store] = lambda: dedupe
    app.dependency_overrides[get_enqueuer] = lambda: state["enqueuer"]
    app.dependency_overrides[get_rate_limiter] = lambda: state["limiter"]
    app.dependency_overrides[get_store] = lambda: state["store"]
    state["client"] = TestClient(app)
    state["redis"] = r
    yield state
    app.dependency_overrides.clear()


@pytest.fixture
def client(env):
    return env["client"]


def pr_payload(action="opened", draft=False, installation=99):
    return {
        "action": action,
        "number": 42,
        "pull_request": {"draft": draft, "head": {"sha": "abc123"}},
        "repository": {"full_name": "monisha/demo"},
        "installation": {"id": installation},
    }


def send(client, payload, event="pull_request", secret=SECRET, delivery=None, signature=None):
    body = json.dumps(payload).encode()
    headers = {
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": delivery or str(uuid.uuid4()),
        "X-Hub-Signature-256": signature or compute_signature(body, secret),
        "Content-Type": "application/json",
    }
    return client.post("/webhook", content=body, headers=headers)


def test_signature_matches_github_example():
    sig = compute_signature(b"Hello, World!", "It's a Secret to Everybody")
    assert sig == "sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17"


def test_signature_rejects_wrong_secret_and_missing_header():
    body = b"{}"
    assert is_valid_signature(body, compute_signature(body, SECRET), SECRET)
    assert not is_valid_signature(body, compute_signature(body, "wrong"), SECRET)
    assert not is_valid_signature(body, None, SECRET)


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_opened_pr_is_queued(env):
    r = send(env["client"], pr_payload())
    assert r.status_code == 202
    assert r.json()["status"] == "accepted"
    assert r.json()["job_key"] == "monisha/demo#42@abc123"
    assert r.json()["job_id"] == "job-1"
    [job] = env["enqueuer"].jobs
    assert (job.repo, job.pr_number, job.head_sha, job.installation_id) == ("monisha/demo", 42, "abc123", 99)


def test_bad_signature_is_rejected(env):
    assert send(env["client"], pr_payload(), secret="attacker-guess").status_code == 401
    assert env["enqueuer"].jobs == []


def test_tampered_body_is_rejected(client):
    sig = compute_signature(json.dumps(pr_payload()).encode(), SECRET)
    tampered = pr_payload()
    tampered["number"] = 7
    assert send(client, tampered, signature=sig).status_code == 401


def test_duplicate_delivery_is_skipped(env):
    assert send(env["client"], pr_payload(), delivery="same-id").json()["status"] == "accepted"
    assert send(env["client"], pr_payload(), delivery="same-id").json()["status"] == "duplicate"
    assert len(env["enqueuer"].jobs) == 1


@pytest.mark.parametrize("action", ["closed", "labeled", "edited"])
def test_irrelevant_actions_are_ignored(env, action):
    assert send(env["client"], pr_payload(action=action)).json()["status"] == "ignored"
    assert env["enqueuer"].jobs == []


def test_draft_pr_is_ignored(client):
    assert send(client, pr_payload(draft=True)).json() == {
        "status": "ignored",
        "reason": "draft pull request",
    }


def test_new_commits_trigger_review(client):
    assert send(client, pr_payload(action="synchronize")).json()["status"] == "accepted"


def test_ping(client):
    assert send(client, {"hook_id": 1}, event="ping").json() == {"status": "pong"}


def test_missing_secret_fails_closed(client):
    app.dependency_overrides[get_settings] = lambda: Settings(github_webhook_secret="")
    assert send(client, pr_payload()).status_code == 500


def test_rate_limit_per_installation(env):
    env["limiter"] = RateLimiter(env["redis"], limit=2)
    statuses = [send(env["client"], pr_payload()).json()["status"] for _ in range(3)]
    assert statuses == ["accepted", "accepted", "rate_limited"]
    assert send(env["client"], pr_payload(installation=5)).json()["status"] == "accepted"
    assert len(env["enqueuer"].jobs) == 3


def test_installation_events_are_saved(env):
    payload = {"action": "created", "installation": {"id": 12, "account": {"login": "monisha"}}}
    assert send(env["client"], payload, event="installation").json() == {"status": "noted"}
    assert env["store"].installations[12] == {"account": "monisha", "active": True}

    payload["action"] = "deleted"
    send(env["client"], payload, event="installation")
    assert env["store"].installations[12]["active"] is False
