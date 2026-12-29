import hashlib
import logging
from dataclasses import asdict
from functools import lru_cache
from typing import Protocol

import redis

from app.config import get_settings
from app.webhooks import ReviewRequest

log = logging.getLogger(__name__)

ACTIVE = {"queued", "started", "deferred", "scheduled"}


def job_id_for(job_key: str) -> str:
    return "review-" + hashlib.sha256(job_key.encode()).hexdigest()[:24]


class Enqueuer(Protocol):
    def enqueue_review(self, req: ReviewRequest) -> str: ...


class RQEnqueuer:
    def __init__(self, client: redis.Redis, queue_name: str):
        self.redis = client
        self.queue_name = queue_name

    def enqueue_review(self, req: ReviewRequest) -> str:
        from rq import Queue, Retry
        from rq.exceptions import NoSuchJobError
        from rq.job import Job

        job_id = job_id_for(req.job_key)
        try:
            status = Job.fetch(job_id, connection=self.redis).get_status(refresh=True)
            if status and str(getattr(status, "value", status)) in ACTIVE:
                log.info("job %s already %s", job_id, status)
                return job_id
        except NoSuchJobError:
            pass

        Queue(self.queue_name, connection=self.redis).enqueue(
            "app.worker.run_review",
            asdict(req),
            job_id=job_id,
            retry=Retry(max=3, interval=[15, 60, 180]),
            job_timeout=900,
            result_ttl=86400,
            failure_ttl=7 * 86400,
        )
        return job_id


@lru_cache
def get_enqueuer() -> Enqueuer:
    settings = get_settings()
    return RQEnqueuer(redis.Redis.from_url(settings.redis_url), settings.review_queue)
