"""Celery workers: background processing of alerts.

celery -A app.workers.celery_app worker   # processes tasks
celery -A app.workers.celery_app beat     # schedules the outbox relay
"""
