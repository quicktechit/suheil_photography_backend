"""Local development settings (works cleanly in PyCharm without Docker)."""
from .base import *  # noqa: F403, F401

DEBUG = True
ALLOWED_HOSTS = ["*"]

# Default to local media folder unless USE_S3_STORAGE=True is set in .env
USE_S3_STORAGE = env.bool("USE_S3_STORAGE", default=False)  # noqa: F405
if not USE_S3_STORAGE:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }

# Run Celery tasks inline when Redis is not running locally in PyCharm
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=True)  # noqa: F405
CELERY_TASK_EAGER_PROPAGATES = True

# Print booking inquiry emails directly in the PyCharm console
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
