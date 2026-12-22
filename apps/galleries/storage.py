"""S3/Cloudflare R2 storage helpers and local media fallback utilities."""
import boto3
from botocore.config import Config
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from storages.backends.s3boto3 import S3Boto3Storage


class SuhailMediaStorage(S3Boto3Storage):
    """Optimized storage backend with immutable CDN cache headers."""
    file_overwrite = False
    default_acl = None
    querystring_auth = True
    object_parameters = {
        "CacheControl": "public, max-age=31536000, immutable",
    }


def get_s3_client():
    """Return a configured boto3 S3 client supporting AWS S3, Cloudflare R2, and MinIO."""
    return boto3.client(
        "s3",
        endpoint_url=settings.AWS_S3_ENDPOINT_URL or None,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
        region_name=settings.AWS_S3_REGION_NAME or "auto",
        config=Config(
            signature_version="s3v4",
            retries={"max_attempts": 3, "mode": "standard"},
            max_pool_connections=50,
        ),
    )


def save_media_bytes(
    object_key: str,
    data: bytes,
    content_type: str = "application/octet-stream",
    cache_control: str = "public, max-age=31536000, immutable",
) -> str:
    """Save raw bytes to S3/R2 when enabled, or Django default_storage (local media) otherwise."""
    if settings.USE_S3_STORAGE:
        get_s3_client().put_object(
            Bucket=settings.AWS_STORAGE_BUCKET_NAME,
            Key=object_key,
            Body=data,
            ContentType=content_type,
            CacheControl=cache_control,
        )
        return object_key

    if default_storage.exists(object_key):
        default_storage.delete(object_key)
    return default_storage.save(object_key, ContentFile(data))


def read_media_bytes(object_key: str) -> bytes:
    """Read raw bytes from S3/R2 when enabled, or Django default_storage (local media) otherwise."""
    if settings.USE_S3_STORAGE:
        response = get_s3_client().get_object(
            Bucket=settings.AWS_STORAGE_BUCKET_NAME,
            Key=object_key,
        )
        return response["Body"].read()

    with default_storage.open(object_key, "rb") as fh:
        return fh.read()


def generate_presigned_download_url(object_key: str, filename: str | None = None, ttl: int | None = None) -> str:
    """Create a short-lived signed URL with Content-Disposition attachment for full-res downloads."""
    client = get_s3_client()
    params = {
        "Bucket": settings.AWS_STORAGE_BUCKET_NAME,
        "Key": object_key,
    }
    if filename:
        safe_name = filename.replace('"', "")
        params["ResponseContentDisposition"] = f'attachment; filename="{safe_name}"'
    return client.generate_presigned_url(
        "get_object",
        Params=params,
        ExpiresIn=ttl or settings.PRESIGNED_DOWNLOAD_TTL_SECONDS,
    )
