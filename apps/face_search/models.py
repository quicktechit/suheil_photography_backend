"""pgvector face embedding storage and privacy-first search session logs."""
import uuid
from django.db import models
from pgvector.django import HnswIndex, VectorField
from apps.galleries.models import Event, EventPhoto


class PhotoFaceEmbedding(models.Model):
    """512-d normalized InsightFace embedding indexed with pgvector HNSW for sub-10ms search."""
    photo = models.ForeignKey(EventPhoto, on_delete=models.CASCADE, related_name="embeddings")
    event = models.ForeignKey(Event, on_delete=models.CASCADE, db_index=True, related_name="face_embeddings")
    embedding = VectorField(dimensions=512)
    bbox = models.JSONField(help_text="Bounding box [x1, y1, x2, y2]")
    confidence = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            HnswIndex(
                name="idx_face_embedding_hnsw",
                fields=["embedding"],
                m=16,
                ef_construction=64,
                opclasses=["vector_cosine_ops"],
            ),
            models.Index(fields=["event", "photo"]),
        ]


class FaceSearchSession(models.Model):
    """Privacy-first audit record. Guest selfie images are NEVER saved to disk or S3."""
    class Status(models.TextChoices):
        SUCCESS = "success", "Success"
        NO_FACE = "no_face", "No Face Detected"
        MULTIPLE_FACES = "multiple_faces", "Multiple Faces Detected"
        ERROR = "error", "Error"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.SET_NULL, null=True, blank=True)
    matches_count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=24, choices=Status.choices)
    latency_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
