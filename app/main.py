import json
import logging

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status

from app.config import Settings, get_settings
from app.dashboard import router as dashboard_router
from app.dedupe import DedupeStore, get_dedupe_store
from app.github.signature import is_valid_signature
from app.jobs import Enqueuer, get_enqueuer
from app.ratelimit import RateLimiter, get_rate_limiter
from app.store import Store, get_store
from app.webhooks import ReviewRequest, handle_event

logging.basicConfig(
    level=get_settings().log_level,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("app")

app = FastAPI(title="AI Code Reviewer")
app.include_router(dashboard_router)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/webhook", status_code=status.HTTP_202_ACCEPTED)
async def webhook(
    request: Request,
    x_github_event: str = Header(...),
    x_github_delivery: str = Header(...),
    x_hub_signature_256: str | None = Header(None),
    settings: Settings = Depends(get_settings),
    dedupe: DedupeStore = Depends(get_dedupe_store),
    enqueuer: Enqueuer = Depends(get_enqueuer),
    limiter: RateLimiter = Depends(get_rate_limiter),
    store: Store = Depends(get_store),
):
    if not settings.github_webhook_secret:
        log.error("GITHUB_WEBHOOK_SECRET not set")
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "webhook secret not configured")

    body = await request.body()
    if not is_valid_signature(body, x_hub_signature_256, settings.github_webhook_secret):
        log.warning("bad signature on delivery %s", x_github_delivery)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid signature")

    if not dedupe.first_time(x_github_delivery):
        log.info("duplicate delivery %s", x_github_delivery)
        return {"status": "duplicate"}

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "body is not valid JSON")

    result = handle_event(x_github_event, payload)

    if "installation" in result:
        inst = result.pop("installation")
        try:
            store.upsert_installation(inst["id"], inst["account"], inst["active"])
        except Exception as e:
            log.warning("could not save installation %s: %s", inst["id"], e)

    if result["status"] == "accepted":
        req = ReviewRequest(**result["review"])
        if not limiter.allow(str(req.installation_id)):
            log.warning("rate limit reached for installation %s", req.installation_id)
            return {"status": "rate_limited", "job_key": req.job_key}
        result["job_id"] = enqueuer.enqueue_review(req)

    log.info("delivery %s (%s): %s", x_github_delivery, x_github_event, result["status"])
    return result
