import logging

from app.services.alert_processor import AlertProcessor
from app.services.notifier import NotificationError
from app.workers.celery_app import celery_app, settings

logger = logging.getLogger(__name__)


@celery_app.task(name="alerts.process_event")
def process_event(event_id: int) -> None:
    alert_id = AlertProcessor().process_event(event_id)
    if alert_id is not None:
        notify_alert.delay(alert_id)


@celery_app.task(
    name="alerts.notify",
    autoretry_for=(NotificationError,),
    retry_backoff=5,  # 5 s, 10 s, 20 s, ... with jitter
    retry_backoff_max=300,
    retry_jitter=True,
    max_retries=settings.alert_notify_max_attempts - 1,
)
def notify_alert(alert_id: int) -> None:
    AlertProcessor().notify(alert_id)


@celery_app.task(name="outbox.relay")
def relay() -> dict[str, int]:
    """Safety net, run by beat: re-queue work that was never queued or never finished."""
    events, alerts = AlertProcessor().stale_work()
    for event_id in events:
        process_event.delay(event_id)
    for alert_id in alerts:
        notify_alert.delay(alert_id)
    if events or alerts:
        logger.warning("Relay re-queued %d events and %d notifications", len(events), len(alerts))
    return {"events": len(events), "notifications": len(alerts)}
