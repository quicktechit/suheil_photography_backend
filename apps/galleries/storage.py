"""S3/Cloudflare R2, ImgBB, and local media storage helpers."""
import json
import uuid
from pathlib import PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

import boto3
from botocore.config import Config
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from storages.backends.s3boto3 import S3Boto3Storage

_PLACEHOLDER_S3_VALUES = {
    "your-r2-or-s3-access-key",
    "your-r2-or-s3-secret-key",
}


class ImgBBStorageError(RuntimeError):
    """Raised when uploading to ImgBB fails or violates ImgBB limits."""


class S3ConfigurationError(ImproperlyConfigured):
    """Raised when S3/R2 presigned operations are invoked without valid storage settings."""

    def __init__(self, message: str, *, code: str = "s3_not_configured"):
        super().__init__(message)
        self.code = code


def _is_remote_url(value: str) -> bool:
    return bool(value) and value.startswith(("http://", "https://"))


def _build_imgbb_multipart(
    *,
    filename: str,
    data: bytes,
    content_type: str,
    name: str,
) -> tuple[bytes, str]:
    boundary = f"----SuhailImgBB{uuid.uuid4().hex}"
    safe_filename = PurePosixPath(filename).name.replace('"', "") or "image.jpg"
    safe_name = name.replace('"', "")[:120]

    parts = [
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="name"\r\n\r\n'
            f"{safe_name}\r\n"
        ).encode("utf-8"),
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; filename="{safe_filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8"),
        data,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def upload_image_to_imgbb(
    object_key: str,
    data: bytes,
    content_type: str = "image/jpeg",
) -> str:
    """Upload image bytes to ImgBB API v1 and return the direct hosted image URL."""
    api_key = (getattr(settings, "IMGBB_API_KEY", "") or "").strip()
    if not api_key:
        raise ImgBBStorageError("IMGBB_API_KEY is not configured.")

    max_bytes = getattr(settings, "IMGBB_MAX_UPLOAD_BYTES", 32 * 1024 * 1024)
    if len(data) > max_bytes:
        limit_mb = max_bytes // (1024 * 1024)
        raise ImgBBStorageError(f"File exceeds ImgBB {limit_mb} MB upload limit.")

    path = PurePosixPath(object_key)
    body, multipart_content_type = _build_imgbb_multipart(
        filename=path.name or "image.jpg",
        data=data,
        content_type=content_type,
        name=path.stem or "photo",
    )
    upload_url = f"{settings.IMGBB_UPLOAD_URL}?{urlencode({'key': api_key})}"
    req = Request(
        upload_url,
        data=body,
        headers={
            "Content-Type": multipart_content_type,
            "Accept": "application/json",
            "User-Agent": "SuhailBackend/1.0",
        },
        method="POST",
    )

    try:
        with urlopen(req, timeout=60) as resp:
            raw_response = resp.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        try:
            err_json = json.loads(err_body)
            detail = err_json.get("error", {}).get("message") or err_json.get("status_txt") or err_body[:200]
        except Exception:
            detail = err_body[:200] or str(exc.reason)
        raise ImgBBStorageError(f"ImgBB upload failed ({exc.code}): {detail}") from exc
    except URLError as exc:
        raise ImgBBStorageError(f"ImgBB upload request failed: {exc.reason}") from exc

    try:
        payload = json.loads(raw_response)
    except json.JSONDecodeError as exc:
        raise ImgBBStorageError("ImgBB returned a non-JSON response.") from exc

    image_url = (payload.get("data") or {}).get("url")
    if not payload.get("success") or not image_url:
        detail = (payload.get("error") or {}).get("message") or "Missing image URL in response."
        raise ImgBBStorageError(f"ImgBB upload failed: {detail}")
    return str(image_url)


def validate_s3_endpoint_url(endpoint_url: str | None) -> str | None:
    """Validate optional custom S3/R2/MinIO endpoint URL before handing it to botocore."""
    cleaned = (endpoint_url or "").strip()
    if not cleaned:
        return None
    if "<" in cleaned or ">" in cleaned:
        raise S3ConfigurationError(
            f"AWS_S3_ENDPOINT_URL contains a placeholder value ({cleaned!r}). "
            "Set a valid S3, Cloudflare R2, or MinIO endpoint URL.",
            code="invalid_s3_endpoint",
        )
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise S3ConfigurationError(
            f"AWS_S3_ENDPOINT_URL is invalid ({cleaned!r}). Expected an http(s):// URL.",
            code="invalid_s3_endpoint",
        )
    return cleaned


def ensure_s3_configured(*, direct_upload_hint: str | None = None) -> None:
    """Ensure S3/R2 storage is enabled and does not contain .env.example placeholder values."""
    if getattr(settings, "USE_IMGBB_STORAGE", False):
        message = "Presigned S3/R2 uploads are not supported when USE_IMGBB_STORAGE=True."
        if direct_upload_hint:
            message = f"{message} Use {direct_upload_hint} instead."
        raise S3ConfigurationError(message, code="imgbb_presign_unsupported")

    if not settings.USE_S3_STORAGE:
        message = "Presigned S3/R2 uploads require USE_S3_STORAGE=True with valid object storage credentials."
        if direct_upload_hint:
            message = f"{message} For local storage, use {direct_upload_hint} instead."
        raise S3ConfigurationError(message, code="s3_storage_disabled")

    validate_s3_endpoint_url(settings.AWS_S3_ENDPOINT_URL)

    access_key = (settings.AWS_ACCESS_KEY_ID or "").strip()
    secret_key = (settings.AWS_SECRET_ACCESS_KEY or "").strip()
    if access_key in _PLACEHOLDER_S3_VALUES or secret_key in _PLACEHOLDER_S3_VALUES:
        raise S3ConfigurationError(
            "AWS_ACCESS_KEY_ID or AWS_SECRET_ACCESS_KEY is still set to a placeholder value from .env.example.",
            code="invalid_s3_credentials",
        )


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
    endpoint_url = validate_s3_endpoint_url(settings.AWS_S3_ENDPOINT_URL)
    try:
        return boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
            aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
            region_name=settings.AWS_S3_REGION_NAME or "auto",
            config=Config(
                signature_version="s3v4",
                retries={"max_attempts": 3, "mode": "standard"},
                max_pool_connections=50,
            ),
        )
    except ValueError as exc:
        raise S3ConfigurationError(str(exc), code="invalid_s3_endpoint") from exc


def save_media_bytes(
    object_key: str,
    data: bytes,
    content_type: str = "application/octet-stream",
    cache_control: str = "public, max-age=31536000, immutable",
) -> str:
    """Save raw bytes to ImgBB, S3/R2, or Django default_storage (local media)."""
    if getattr(settings, "USE_IMGBB_STORAGE", False):
        return upload_image_to_imgbb(object_key, data, content_type=content_type)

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
    """Read raw bytes from a remote URL (ImgBB), S3/R2, or Django default_storage (local media)."""
    if _is_remote_url(object_key):
        req = Request(object_key, headers={"User-Agent": "SuhailBackend/1.0"})
        with urlopen(req, timeout=60) as resp:
            return resp.read()

    if settings.USE_S3_STORAGE:
        response = get_s3_client().get_object(
            Bucket=settings.AWS_STORAGE_BUCKET_NAME,
            Key=object_key,
        )
        return response["Body"].read()

    with default_storage.open(object_key, "rb") as fh:
        return fh.read()


def delete_media_object(object_key: str) -> bool:
    """Delete a stored object from S3/R2 or local media. Remote URLs (ImgBB) are skipped."""
    if not object_key or _is_remote_url(object_key):
        return False

    if settings.USE_S3_STORAGE:
        get_s3_client().delete_object(
            Bucket=settings.AWS_STORAGE_BUCKET_NAME,
            Key=object_key,
        )
        return True

    if default_storage.exists(object_key):
        default_storage.delete(object_key)
        return True
    return False


def generate_presigned_download_url(object_key: str, filename: str | None = None, ttl: int | None = None) -> str:
    """Return direct hosted URL for ImgBB objects or a short-lived signed S3/R2 download URL."""
    if _is_remote_url(object_key):
        return object_key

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
