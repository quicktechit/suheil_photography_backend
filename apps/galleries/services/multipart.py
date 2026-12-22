"""Presigned single PUT & S3 Multipart upload service for large mobile photo uploads."""
import math
import uuid
from pathlib import PurePosixPath
from django.conf import settings
from apps.galleries.storage import get_s3_client

SAFE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".tif", ".tiff", ".dng", ".cr3", ".arw", ".nef"}


def build_original_object_key(event_slug: str, filename: str, photo_id: uuid.UUID) -> str:
    ext = PurePosixPath(filename).suffix.lower()
    if ext not in SAFE_EXTENSIONS:
        ext = ".jpg"
    return f"events/{event_slug}/originals/{photo_id}{ext}"


def create_presigned_upload_plan(
    *,
    object_key: str,
    content_type: str,
    file_size_bytes: int,
) -> dict:
    """
    Chooses the optimal upload strategy:
    - < 10 MB: Single presigned PUT URL (minimal round trips)
    - >= 10 MB: S3 Multipart Upload with 8 MB parts for resumable mobile transfers
    """
    client = get_s3_client()
    bucket = settings.AWS_STORAGE_BUCKET_NAME
    ttl = settings.PRESIGNED_UPLOAD_TTL_SECONDS
    threshold = settings.MULTIPART_THRESHOLD_BYTES
    part_size = settings.MULTIPART_PART_SIZE_BYTES

    if file_size_bytes < threshold:
        put_url = client.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": bucket,
                "Key": object_key,
                "ContentType": content_type,
                "CacheControl": "public, max-age=31536000, immutable",
            },
            ExpiresIn=ttl,
        )
        return {
            "mode": "single_put",
            "upload_url": put_url,
            "headers": {
                "Content-Type": content_type,
                "Cache-Control": "public, max-age=31536000, immutable",
            },
            "multipart_upload_id": "",
            "part_size_bytes": file_size_bytes,
            "part_count": 1,
            "parts": [],
        }

    mp = client.create_multipart_upload(
        Bucket=bucket,
        Key=object_key,
        ContentType=content_type,
        CacheControl="public, max-age=31536000, immutable",
    )
    upload_id = mp["UploadId"]
    part_count = max(1, math.ceil(file_size_bytes / part_size))

    parts = []
    for part_number in range(1, part_count + 1):
        url = client.generate_presigned_url(
            "upload_part",
            Params={
                "Bucket": bucket,
                "Key": object_key,
                "UploadId": upload_id,
                "PartNumber": part_number,
            },
            ExpiresIn=ttl,
        )
        parts.append({"part_number": part_number, "url": url})

    return {
        "mode": "multipart",
        "upload_url": "",
        "headers": {"Content-Type": content_type},
        "multipart_upload_id": upload_id,
        "part_size_bytes": part_size,
        "part_count": part_count,
        "parts": parts,
    }


def complete_multipart_upload(*, object_key: str, upload_id: str, parts: list[dict]) -> dict:
    """Finalize S3/R2 multipart upload from list of {part_number, etag} dicts."""
    client = get_s3_client()
    sorted_parts = sorted(
        [{"PartNumber": p["part_number"], "ETag": p["etag"]} for p in parts],
        key=lambda item: item["PartNumber"],
    )
    return client.complete_multipart_upload(
        Bucket=settings.AWS_STORAGE_BUCKET_NAME,
        Key=object_key,
        UploadId=upload_id,
        MultipartUpload={"Parts": sorted_parts},
    )


def abort_multipart_upload(*, object_key: str, upload_id: str) -> None:
    client = get_s3_client()
    client.abort_multipart_upload(
        Bucket=settings.AWS_STORAGE_BUCKET_NAME,
        Key=object_key,
        UploadId=upload_id,
    )
