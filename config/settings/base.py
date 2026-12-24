"""Base Django settings for Suhail for Photography Services backend."""
from datetime import timedelta
from pathlib import Path
import environ

BASE_DIR = Path(__file__).resolve().parent.parent.parent
env = environ.Env(
    DEBUG=(bool, False),
    USE_S3_STORAGE=(bool, True),
    USE_IMGBB_STORAGE=(bool, False),
    IMGBB_UPLOAD_URL=(str, "https://api.imgbb.com/1/upload"),
    BULK_MAX_FILES_PER_BATCH=(int, 200),
    MULTIPART_THRESHOLD_BYTES=(int, 10 * 1024 * 1024),   # 10 MB
    MULTIPART_PART_SIZE_BYTES=(int, 8 * 1024 * 1024),     # 8 MB per part
    MAX_IMAGE_UPLOAD_BYTES=(int, 250 * 1024 * 1024),      # 250 MB per RAW/TIFF
    PRESIGNED_UPLOAD_TTL_SECONDS=(int, 3600),
    PRESIGNED_DOWNLOAD_TTL_SECONDS=(int, 900),
    FACE_COSINE_THRESHOLD=(float, 0.60),
    FACE_MODEL_NAME=(str, "antelopev2"),
    FACE_DET_SIZE=(int, 640),
    FACE_INDEX_DET_SIZE=(int, 1280),
    FACE_DET_THRESH=(float, 0.50),
    FACE_INDEX_DET_THRESH=(float, 0.35),
    FACE_MIN_BBOX_PX=(int, 20),
)
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("SECRET_KEY", default="dev-insecure-key-change-in-production")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party
    "rest_framework",
    "rest_framework_simplejwt",
    "drf_spectacular",
    "corsheaders",
    "django_filters",
    "storages",
    # Local apps
    "apps.galleries",
    "apps.face_search",
    "apps.bookings",
    "apps.studio",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {
    "default": env.db(
        "DATABASE_URL",
        default="postgres://suhail:suhail_secret@localhost:5432/suhail_db",
    )
}
DATABASES["default"]["CONN_MAX_AGE"] = 60
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True

# Prevent accidental huge request bodies hitting Django workers (mobile uploads go direct to S3/R2)
DATA_UPLOAD_MAX_MEMORY_SIZE = 15 * 1024 * 1024  # 15 MB (for selfie search + JSON bulk confirm)
FILE_UPLOAD_MAX_MEMORY_SIZE = 15 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 2000

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Qatar"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Object Storage (S3 / Cloudflare R2 / MinIO)
USE_S3_STORAGE = env("USE_S3_STORAGE")
AWS_ACCESS_KEY_ID = env("AWS_ACCESS_KEY_ID", default="")
AWS_SECRET_ACCESS_KEY = env("AWS_SECRET_ACCESS_KEY", default="")
AWS_STORAGE_BUCKET_NAME = env("AWS_STORAGE_BUCKET_NAME", default="suhail-media")
AWS_S3_REGION_NAME = env("AWS_S3_REGION_NAME", default="auto")
AWS_S3_ENDPOINT_URL = env("AWS_S3_ENDPOINT_URL", default=None)
AWS_S3_CUSTOM_DOMAIN = env("AWS_S3_CUSTOM_DOMAIN", default=None)
AWS_S3_SIGNATURE_VERSION = "s3v4"
AWS_S3_FILE_OVERWRITE = False
AWS_DEFAULT_ACL = None
AWS_QUERYSTRING_AUTH = True
AWS_S3_OBJECT_PARAMETERS = {
    "CacheControl": "public, max-age=31536000, immutable",
}

if USE_S3_STORAGE:
    STORAGES = {
        "default": {"BACKEND": "apps.galleries.storage.SuhailMediaStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }

# ImgBB image hosting (optional alternative to S3/R2 — max 32 MB per image, public URLs)
USE_IMGBB_STORAGE = env("USE_IMGBB_STORAGE")
IMGBB_API_KEY = env("IMGBB_API_KEY", default="")
IMGBB_UPLOAD_URL = env("IMGBB_UPLOAD_URL")
IMGBB_MAX_UPLOAD_BYTES = 32 * 1024 * 1024

# Bulk upload & media pipeline tunables
BULK_MAX_FILES_PER_BATCH = env("BULK_MAX_FILES_PER_BATCH")
MULTIPART_THRESHOLD_BYTES = env("MULTIPART_THRESHOLD_BYTES")
MULTIPART_PART_SIZE_BYTES = env("MULTIPART_PART_SIZE_BYTES")
MAX_IMAGE_UPLOAD_BYTES = env("MAX_IMAGE_UPLOAD_BYTES")
PRESIGNED_UPLOAD_TTL_SECONDS = env("PRESIGNED_UPLOAD_TTL_SECONDS")
PRESIGNED_DOWNLOAD_TTL_SECONDS = env("PRESIGNED_DOWNLOAD_TTL_SECONDS")

ALLOWED_IMAGE_CONTENT_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/heic",
    "image/heif",
    "image/tiff",
    "image/x-adobe-dng",
    "image/x-canon-cr3",
    "image/x-sony-arw",
    "image/x-nikon-nef",
}

# Face recognition settings
FACE_MODEL_NAME = env("FACE_MODEL_NAME")
FACE_COSINE_THRESHOLD = env("FACE_COSINE_THRESHOLD")
FACE_DET_SIZE = env("FACE_DET_SIZE")
FACE_INDEX_DET_SIZE = env("FACE_INDEX_DET_SIZE")
FACE_DET_THRESH = env("FACE_DET_THRESH")
FACE_INDEX_DET_THRESH = env("FACE_INDEX_DET_THRESH")
FACE_MIN_BBOX_PX = env("FACE_MIN_BBOX_PX")

# DRF & OpenAPI
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticatedOrReadOnly",
    ),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_FILTER_BACKENDS": (
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ),
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 48,
    "DEFAULT_THROTTLE_RATES": {
        "bookings": "5/hour",
        "face_search": "20/minute",
        "pin_verify": "10/minute",
        "bulk_presign": "120/minute",
        "public_bulk_upload": "60/minute",
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(hours=8),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=14),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": False,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Suhail for Photography Services API",
    "DESCRIPTION": (
        "Production REST API for high-resolution bulk mobile uploads (S3/R2 presigned & "
        "multipart), asynchronous Celery image optimization, pgvector face search, "
        "and bilingual wedding gallery management."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

# CORS
CORS_ALLOWED_ORIGINS = env.list(
    "CORS_ALLOWED_ORIGINS",
    default=[
        "https://graceful-pony-228125.netlify.app",
        "http://localhost:5173",
        "http://localhost:5174",
        "http://localhost:3000",
        "http://192.168.0.134:5174",
    ],
)
CORS_ALLOW_HEADERS = [
    "accept",
    "accept-encoding",
    "authorization",
    "content-type",
    "dnt",
    "idempotency-key",
    "origin",
    "user-agent",
    "x-csrftoken",
    "x-requested-with",
    "x-event-token",
]

# Celery + Redis (dedicated queues for fast response isolation)
CELERY_BROKER_URL = env("REDIS_URL", default="redis://localhost:6379/0")
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", default="redis://localhost:6379/1")
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_ROUTES = {
    "apps.galleries.tasks.generate_photo_derivatives": {"queue": "media_fast"},
    "apps.face_search.tasks.extract_photo_face_embeddings": {"queue": "face_index"},
    "apps.bookings.tasks.notify_studio_new_booking": {"queue": "notifications"},
    "apps.galleries.tasks.cleanup_stale_multipart_uploads": {"queue": "maintenance"},
}

# Notifications
STUDIO_COORDINATOR_EMAIL = env("STUDIO_COORDINATOR_EMAIL", default="bookings@suhailphoto.qa")
WHATSAPP_WEBHOOK_URL = env("WHATSAPP_WEBHOOK_URL", default="")
WHATSAPP_API_TOKEN = env("WHATSAPP_API_TOKEN", default="")
EMAIL_HOST = env("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = True
