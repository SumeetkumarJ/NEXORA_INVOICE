import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("nexora")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    "mark-overdue-invoices": {
        "task": "apps.billing.tasks.mark_overdue_notifications",
        "schedule": crontab(hour=6, minute=0),
    },
}
