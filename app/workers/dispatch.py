"""Queue background work from the API without ever failing the request because of it."""

import logging

from app.core.config import get_settings
from app.db.redis import redis_breaker

logger = logging.getLogger(__name__)


def queue_alert_event(event_id: int) -> None:
    """Best effort. If the broker is down, the event stays in the outbox and the relay
    queues it later, so a broker outage delays an alert but never loses it."""
    from app.workers.tasks import process_event  # import here: keeps Celery out of startup

    eager = get_settings().celery_task_always_eager
    if redis_breaker.is_open() and not eager:
        return  # the broker is the same Redis; don't wait for a timeout we expect
    try:
        process_event.delay(event_id)
    except Exception:
        if not eager:
            redis_breaker.record_failure()
        logger.warning(
            "Could not queue outbox event %s; the relay will retry", event_id, exc_info=True
        )
