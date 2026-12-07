"""Celery application. Redis is the broker: the API enqueues, workers do the slow work."""

from celery import Celery
from celery.signals import setup_logging, worker_ready

from app.config import get_settings
from app.log import configure_logging
from app.tracing import configure_tracing

settings = get_settings()

celery_app = Celery("stabilizer", broker=settings.redis_url, backend=settings.redis_url, include=["workers.tasks"])
celery_app.conf.update(
    task_acks_late=True,  # a job is only removed from Redis once it finished, so crashes cause a retry
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,  # fair FIFO dispatch across workers for long-running jobs
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    result_expires=3600,
    timezone="UTC",
)

if settings.poll_interval_seconds > 0:
    celery_app.conf.beat_schedule = {
        "poll-failed-runs": {"task": "runs.poll", "schedule": float(settings.poll_interval_seconds)},
        "refresh-pull-requests": {"task": "prs.refresh", "schedule": float(settings.poll_interval_seconds)},
    }
celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "reap-stuck-incidents": {"task": "incidents.reap_stuck", "schedule": 600.0},
    "sandbox-status": {"task": "system.sandbox_status", "schedule": 600.0},
}


configure_tracing()


@setup_logging.connect
def _configure_worker_logging(**_: object) -> None:
    configure_logging(settings.log_level, settings.log_json)


@worker_ready.connect
def _report_sandbox(**_: object) -> None:
    celery_app.send_task("system.sandbox_status")
