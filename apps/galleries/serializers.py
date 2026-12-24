"""Serializers for public galleries and high-volume mobile bulk uploads."""
from django.conf import settings
from rest_framework import serializers
from apps.galleries.models import Event, EventPhoto, UploadBatch


def _build_public_media_url(key: str) -> str:
    if not key:
        return ""
    if key.startswith(("http://", "https://")):
        return key
    if settings.USE_S3_STORAGE and settings.AWS_S3_CUSTOM_DOMAIN:
        return f"https://{settings.AWS_S3_CUSTOM_DOMAIN}/{key}"
    return f"{settings.MEDIA_URL}{key}"


class EventPhotoSerializer(serializers.ModelSerializer):
    preview_url = serializers.SerializerMethodField()
    thumbnail_url = serializers.SerializerMethodField()

    class Meta:
        model = EventPhoto
        fields = [
            "id",
            "original_filename",
            "content_type",
            "file_size_bytes",
            "width",
            "height",
            "preview_url",
            "thumbnail_url",
            "sort_order",
            "is_cover",
            "face_index_status",
            "faces_detected",
            "created_at",
        ]

    def get_preview_url(self, obj: EventPhoto) -> str:
        return _build_public_media_url(obj.preview_key)

    def get_thumbnail_url(self, obj: EventPhoto) -> str:
        return _build_public_media_url(obj.thumbnail_key)


class AdminEventPhotoSerializer(EventPhotoSerializer):
    original_url = serializers.SerializerMethodField()

    class Meta(EventPhotoSerializer.Meta):
        fields = EventPhotoSerializer.Meta.fields + [
            "original_url",
            "batch",
            "sha256_checksum",
            "processing_error",
            "processed_at",
        ]

    def get_original_url(self, obj: EventPhoto) -> str:
        return _build_public_media_url(obj.original_key)


class EventListSerializer(serializers.ModelSerializer):
    photo_count = serializers.IntegerField(read_only=True)
    indexed_count = serializers.IntegerField(read_only=True)
    cover_thumbnail_url = serializers.SerializerMethodField()

    class Meta:
        model = Event
        fields = [
            "id",
            "slug",
            "code",
            "name_en",
            "name_ar",
            "date_label_en",
            "date_label_ar",
            "event_date",
            "venue_en",
            "venue_ar",
            "tag_en",
            "tag_ar",
            "description_en",
            "description_ar",
            "access_mode",
            "watermark_enabled",
            "is_published",
            "photo_count",
            "indexed_count",
            "cover_thumbnail_url",
            "created_at",
        ]

    def get_cover_thumbnail_url(self, obj: Event) -> str:
        cover = getattr(obj, "cover_photo_key", "")
        return _build_public_media_url(cover) if cover else ""


class EventDetailSerializer(EventListSerializer):
    photos = EventPhotoSerializer(many=True, read_only=True)

    class Meta(EventListSerializer.Meta):
        fields = EventListSerializer.Meta.fields + ["photos"]


class BulkPresignItemSerializer(serializers.Serializer):
    client_id = serializers.CharField(max_length=128)
    filename = serializers.CharField(max_length=255)
    content_type = serializers.CharField(max_length=100)
    file_size_bytes = serializers.IntegerField(min_value=1)
    sha256_checksum = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    sort_order = serializers.IntegerField(min_value=0, required=False, default=0)

    def validate_content_type(self, value: str) -> str:
        normalized = value.lower().strip()
        if normalized not in settings.ALLOWED_IMAGE_CONTENT_TYPES:
            raise serializers.ValidationError(f"Unsupported image content type: {value}")
        return normalized

    def validate_file_size_bytes(self, value: int) -> int:
        if value > settings.MAX_IMAGE_UPLOAD_BYTES:
            limit_mb = settings.MAX_IMAGE_UPLOAD_BYTES // (1024 * 1024)
            raise serializers.ValidationError(f"File exceeds {limit_mb} MB limit.")
        return value


class BulkPresignRequestSerializer(serializers.Serializer):
    source_device = serializers.CharField(max_length=120, required=False, allow_blank=True, default="mobile-app")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    files = BulkPresignItemSerializer(many=True, min_length=1)

    def validate_files(self, value):
        limit = settings.BULK_MAX_FILES_PER_BATCH
        if len(value) > limit:
            raise serializers.ValidationError(f"Maximum {limit} files allowed per batch request.")
        return value


class MultipartPartETagSerializer(serializers.Serializer):
    part_number = serializers.IntegerField(min_value=1)
    etag = serializers.CharField(max_length=128)


class BulkConfirmItemSerializer(serializers.Serializer):
    photo_id = serializers.UUIDField()
    parts = MultipartPartETagSerializer(many=True, required=False, default=list)


class BulkConfirmRequestSerializer(serializers.Serializer):
    batch_id = serializers.UUIDField(required=False)
    items = BulkConfirmItemSerializer(many=True, min_length=1)


class UploadBatchSerializer(serializers.ModelSerializer):
    class Meta:
        model = UploadBatch
        fields = [
            "id",
            "event",
            "source_device",
            "total_files",
            "total_bytes",
            "confirmed_files",
            "failed_files",
            "status",
            "created_at",
            "updated_at",
        ]
