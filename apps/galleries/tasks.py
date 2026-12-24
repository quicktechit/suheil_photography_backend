"""Celery asynchronous tasks for fast high-resolution photo optimization."""
import importlib.util
import logging
from datetime import timedelta
from celery import shared_task
from django.conf import settings
from django.utils import timezone

from apps.galleries.models import EventPhoto, UploadBatch
from apps.galleries.services.image_processor import generate_webp_derivatives
from apps.galleries.services.multipart import abort_multipart_upload
from apps.galleries.storage import read_media_bytes, save_media_bytes

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    queue="media_fast",
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=300,
    max_retries=3,
    acks_late=True,
)
def generate_photo_derivatives(self, photo_id: str) -> dict:
    """
    Read original high-res photo from storage (S3/R2 or local media), generate WebP preview
    (1600px) and thumbnail (600px), store back with immutable CDN headers, and chain
    face embedding extraction onto the isolated `face_index` queue.
    """
    photo = EventPhoto.objects.select_related("event").get(id=photo_id)
    photo.face_index_status = EventPhoto.ProcessingStatus.PROCESSING
    photo.processing_error = ""
    photo.save(update_fields=["face_index_status", "processing_error"])

    try:
        raw_bytes = read_media_bytes(photo.original_key)

        preview_bytes, thumb_bytes, width, height = generate_webp_derivatives(
            raw_bytes,
            apply_watermark=photo.event.watermark_enabled,
        )

        preview_key = f"events/{photo.event.slug}/previews/{photo.id}.webp"
        thumb_key = f"events/{photo.event.slug}/thumbnails/{photo.id}.webp"

        cache_header = "public, max-age=31536000, immutable"
        stored_preview_key = save_media_bytes(
            preview_key, preview_bytes, content_type="image/webp", cache_control=cache_header
        )
        stored_thumb_key = save_media_bytes(
            thumb_key, thumb_bytes, content_type="image/webp", cache_control=cache_header
        )

        photo.preview_key = stored_preview_key
        photo.thumbnail_key = stored_thumb_key
        photo.width = width
        photo.height = height
        photo.save(update_fields=["preview_key", "thumbnail_key", "width", "height"])

        # Dispatch face embedding extraction to dedicated AI worker queue
        if getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False) and not importlib.util.find_spec("insightface"):
            logger.warning("Skipping face indexing for photo %s: insightface is not installed locally.", photo_id)
            photo.face_index_status = EventPhoto.ProcessingStatus.PENDING
            photo.processing_error = ""
            photo.save(update_fields=["face_index_status", "processing_error"])
        else:
            from apps.face_search.tasks import extract_photo_face_embeddings
            extract_photo_face_embeddings.delay(str(photo.id))

        return {"photo_id": str(photo.id), "width": width, "height": height}

    except Exception as exc:
        logger.exception("Failed derivative processing for photo %s", photo_id)
        photo.face_index_status = EventPhoto.ProcessingStatus.FAILED
        photo.processing_error = str(exc)[:500]
        photo.save(update_fields=["face_index_status", "processing_error"])
        raise


@shared_task(queue="maintenance")
def cleanup_stale_multipart_uploads() -> int:
    """Abort orphaned multipart uploads older than 24h to avoid wasted cloud storage cost."""
    cutoff = timezone.now() - timedelta(hours=24)
    stale = EventPhoto.objects.filter(
        face_index_status=EventPhoto.ProcessingStatus.AWAITING_UPLOAD,
        created_at__lt=cutoff,
    ).exclude(multipart_upload_id="")

    aborted = 0
    for photo in stale.iterator(chunk_size=100):
        try:
            abort_multipart_upload(
                object_key=photo.original_key,
                upload_id=photo.multipart_upload_id,
            )
            photo.multipart_upload_id = ""
            photo.face_index_status = EventPhoto.ProcessingStatus.FAILED
            photo.processing_error = "Upload expired after 24 hours without completion."
            photo.save(update_fields=["multipart_upload_id", "face_index_status", "processing_error"])
            aborted += 1
        except Exception as exc:
            logger.warning("Could not abort multipart upload %s: %s", photo.id, exc)

    # Mark stale batches completed/partial
    UploadBatch.objects.filter(
        status__in=[UploadBatch.Status.INITIATED, UploadBatch.Status.UPLOADING],
        created_at__lt=cutoff,
    ).update(status=UploadBatch.Status.PARTIAL_FAILURE)

    return aborted
