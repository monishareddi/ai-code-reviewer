import logging
from dataclasses import asdict, dataclass

log = logging.getLogger(__name__)

REVIEW_ACTIONS = {"opened", "synchronize", "reopened", "ready_for_review"}
INACTIVE_ACTIONS = {"deleted", "suspend"}


@dataclass(frozen=True)
class ReviewRequest:
    installation_id: int
    repo: str
    pr_number: int
    head_sha: str

    @property
    def job_key(self) -> str:
        return f"{self.repo}#{self.pr_number}@{self.head_sha}"


def handle_event(event: str, payload: dict) -> dict:
    if event == "ping":
        log.info("ping from github, hook %s", payload.get("hook_id"))
        return {"status": "pong"}

    if event in ("installation", "installation_repositories"):
        inst = payload.get("installation") or {}
        account = (inst.get("account") or {}).get("login")
        action = payload.get("action")
        log.info("installation %s by %s", action, account)
        if "id" not in inst:
            return {"status": "noted"}
        return {
            "status": "noted",
            "installation": {
                "id": int(inst["id"]),
                "account": account,
                "active": action not in INACTIVE_ACTIONS,
            },
        }

    if event == "pull_request":
        return handle_pull_request(payload)

    return {"status": "ignored", "reason": f"event '{event}' not handled"}


def handle_pull_request(payload: dict) -> dict:
    action = payload.get("action")
    pr = payload.get("pull_request") or {}

    if action not in REVIEW_ACTIONS:
        return {"status": "ignored", "reason": f"action '{action}' needs no review"}
    if pr.get("draft"):
        return {"status": "ignored", "reason": "draft pull request"}

    try:
        req = ReviewRequest(
            installation_id=int(payload["installation"]["id"]),
            repo=payload["repository"]["full_name"],
            pr_number=int(payload["number"]),
            head_sha=pr["head"]["sha"],
        )
    except (KeyError, TypeError, ValueError):
        return {"status": "ignored", "reason": "payload missing required fields"}

    log.info("review needed: %s", req.job_key)
    return {"status": "accepted", "job_key": req.job_key, "review": asdict(req)}
