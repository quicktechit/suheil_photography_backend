"""Celery application with beat schedule for stale multipart upload cleanup."""
import os
from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")

app = Celery("suhail_backend")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    "cleanup-stale-multipart-uploads": {
        "task": "apps.galleries.tasks.cleanup_stale_multipart_uploads",
        "schedule": crontab(minute=0, hour="*/6"),
    },
}
