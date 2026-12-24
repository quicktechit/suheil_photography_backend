"""Celery task for extracting 512-d face embeddings on the dedicated face_index queue."""
import logging
from celery import shared_task
from django.utils import timezone

from apps.face_search.models import PhotoFaceEmbedding
from apps.face_search.services import extract_faces_from_bytes
from apps.galleries.models import EventPhoto, UploadBatch
from apps.galleries.storage import read_media_bytes

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    queue="face_index",
    autoretry_for=(Exception,),
    retry_backoff=True,
    max_retries=3,
    acks_late=True,
)
def extract_photo_face_embeddings(self, photo_id: str) -> dict:
    photo = EventPhoto.objects.select_related("event", "batch").get(id=photo_id)
    source_key = photo.original_key or photo.preview_key

    try:
        raw_bytes = read_media_bytes(source_key)
        faces = extract_faces_from_bytes(raw_bytes, multi_scale=True)

        # Idempotent re-index
        PhotoFaceEmbedding.objects.filter(photo=photo).delete()
        PhotoFaceEmbedding.objects.bulk_create([
            PhotoFaceEmbedding(
                photo=photo,
                event=photo.event,
                embedding=f["embedding"],
                bbox=f["bbox"],
                confidence=f["confidence"],
            )
            for f in faces
        ])

        photo.faces_detected = len(faces)
        photo.face_index_status = EventPhoto.ProcessingStatus.INDEXED
        photo.processed_at = timezone.now()
        photo.save(update_fields=["faces_detected", "face_index_status", "processed_at"])

        if photo.batch_id:
            _maybe_finalize_batch(photo.batch_id)

        return {"photo_id": str(photo.id), "faces_detected": len(faces)}

    except Exception as exc:
        logger.exception("Face indexing failed for photo %s", photo_id)
        photo.face_index_status = EventPhoto.ProcessingStatus.FAILED
        photo.processing_error = str(exc)[:500]
        photo.save(update_fields=["face_index_status", "processing_error"])
        raise


def _maybe_finalize_batch(batch_id):
    remaining = EventPhoto.objects.filter(
        batch_id=batch_id,
        face_index_status__in=[
            EventPhoto.ProcessingStatus.PENDING,
            EventPhoto.ProcessingStatus.PROCESSING,
        ],
    ).exists()
    if not remaining:
        has_failed = EventPhoto.objects.filter(
            batch_id=batch_id,
            face_index_status=EventPhoto.ProcessingStatus.FAILED,
        ).exists()
        UploadBatch.objects.filter(id=batch_id).update(
            status=UploadBatch.Status.PARTIAL_FAILURE if has_failed else UploadBatch.Status.COMPLETED
        )
