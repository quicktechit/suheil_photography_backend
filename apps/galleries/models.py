"""Models for Events (Albums), High-Res Photos, and Bulk Upload Batches."""
import uuid
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import models


class Event(models.Model):
    class AccessMode(models.TextChoices):
        PUBLIC = "public", "Public Gallery"
        PIN_PROTECTED = "pin_protected", "PIN Protected"
        FACE_ONLY = "face_only", "Face Search Only"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    slug = models.SlugField(max_length=120, unique=True, db_index=True)
    code = models.CharField(max_length=32, unique=True, db_index=True)

    name_en = models.CharField(max_length=200)
    name_ar = models.CharField(max_length=200)
    date_label_en = models.CharField(max_length=100, default="Wedding")
    date_label_ar = models.CharField(max_length=100, default="حفل زفاف")
    event_date = models.DateField(null=True, blank=True, db_index=True)
    venue_en = models.CharField(max_length=200, default="Qatar")
    venue_ar = models.CharField(max_length=200, default="قطر")
    tag_en = models.CharField(max_length=80, blank=True)
    tag_ar = models.CharField(max_length=80, blank=True)
    description_en = models.TextField(blank=True)
    description_ar = models.TextField(blank=True)

    access_mode = models.CharField(
        max_length=20,
        choices=AccessMode.choices,
        default=AccessMode.PUBLIC,
        db_index=True,
    )
    access_pin_hash = models.CharField(max_length=128, blank=True)
    watermark_enabled = models.BooleanField(default=True)
    is_published = models.BooleanField(default=True, db_index=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-event_date", "-created_at"]
        indexes = [
            models.Index(fields=["is_published", "event_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.code} — {self.name_en}"

    def set_pin(self, raw_pin: str) -> None:
        self.access_pin_hash = make_password(raw_pin) if raw_pin else ""

    def check_pin(self, raw_pin: str) -> bool:
        if not self.access_pin_hash:
            return True
        return check_password(raw_pin, self.access_pin_hash)


class UploadBatch(models.Model):
    """Tracks a mobile app bulk upload session for observability and retry recovery."""
    class Status(models.TextChoices):
        INITIATED = "initiated", "Initiated"
        UPLOADING = "uploading", "Uploading"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        PARTIAL_FAILURE = "partial_failure", "Partial Failure"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="upload_batches")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="upload_batches",
    )
    idempotency_key = models.CharField(max_length=128, unique=True, null=True, blank=True)
    source_device = models.CharField(max_length=120, blank=True, help_text="e.g. iOS Mobile App / Android App")
    total_files = models.PositiveIntegerField(default=0)
    total_bytes = models.BigIntegerField(default=0)
    confirmed_files = models.PositiveIntegerField(default=0)
    failed_files = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.INITIATED, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Batch {self.id} ({self.confirmed_files}/{self.total_files})"


class EventPhoto(models.Model):
    class ProcessingStatus(models.TextChoices):
        AWAITING_UPLOAD = "awaiting_upload", "Awaiting Upload"
        PENDING = "pending", "Pending Processing"
        PROCESSING = "processing", "Processing Media"
        INDEXED = "indexed", "Indexed"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="photos")
    batch = models.ForeignKey(
        UploadBatch,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="photos",
    )

    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100, default="image/jpeg")
    file_size_bytes = models.BigIntegerField(default=0)
    sha256_checksum = models.CharField(max_length=64, db_index=True, blank=True)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)

    # S3 / Cloudflare R2 object keys
    original_key = models.CharField(max_length=512, unique=True)
    preview_key = models.CharField(max_length=512, blank=True)
    thumbnail_key = models.CharField(max_length=512, blank=True)

    # Multipart tracking for large RAW/JPEG files (>10 MB)
    multipart_upload_id = models.CharField(max_length=255, blank=True, db_index=True)
    sort_order = models.PositiveIntegerField(default=0, db_index=True)
    is_cover = models.BooleanField(default=False)

    face_index_status = models.CharField(
        max_length=20,
        choices=ProcessingStatus.choices,
        default=ProcessingStatus.AWAITING_UPLOAD,
        db_index=True,
    )
    faces_detected = models.PositiveIntegerField(default=0)
    processing_error = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["sort_order", "created_at"]
        indexes = [
            models.Index(fields=["event", "face_index_status"]),
            models.Index(fields=["event", "sha256_checksum"]),
            models.Index(fields=["face_index_status", "created_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["event", "sha256_checksum"],
                condition=~models.Q(sha256_checksum=""),
                name="unique_event_photo_sha256",
            )
        ]

    def __str__(self) -> str:
        return f"{self.event.code} / {self.original_filename}"
