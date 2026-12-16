from celery import Celery

from app.core.config import get_settings
from app.core.logging import configure_logging

settings = get_settings()
configure_logging(settings.log_level)

celery_app = Celery("fraudshield", broker=settings.broker_url, include=["app.workers.tasks"])
celery_app.conf.update(
    timezone="UTC",
    task_ignore_result=True,  # results live in PostgreSQL, not in the broker
    # Acknowledge a task only after it finished. If a worker dies mid-task, the task is
    # delivered again, which is why every task is safe to run twice.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    # Publishing happens inside an API request: fail fast if the broker is down. The outbox
    # relay picks the work up later, so nothing is lost.
    task_publish_retry=False,
    broker_connection_timeout=1,
    broker_transport_options={"socket_timeout": 1, "socket_connect_timeout": 1},
    broker_connection_retry_on_startup=True,
    task_always_eager=settings.celery_task_always_eager,
    task_eager_propagates=True,
    beat_schedule={
        "relay-outbox": {
            "task": "outbox.relay",
            "schedule": float(settings.outbox_relay_interval_seconds),
        },
    },
)
