"""
Public album discovery & JWT-protected bulk upload API for mobile/web photographers.

Workflow:
1. List available albums: GET /api/v1/public/albums/
2. Select existing or auto-create open album with a custom name: POST /api/v1/public/albums/get-or-create/
3. Preferred direct upload (JWT required, no batch needed): POST /api/v1/studio/events/<slug>/photos/upload/
4. Legacy presigned S3/R2 flow (JWT required):
   - POST /api/v1/public/albums/<slug>/photos/presign/
   - POST /api/v1/public/albums/<slug>/photos/confirm/
5. Poll status: GET /api/v1/public/albums/<slug>/status/
6. Admin image management (Admin JWT required):
   - List album images: GET /api/v1/public/albums/<slug>/photos/
   - View / delete single image: GET|DELETE /api/v1/public/albums/<slug>/photos/<photo_id>/
"""
import logging
import uuid
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils.text import slugify
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema, inline_serializer
from rest_framework import generics, permissions, serializers, status
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.galleries.models import Event, EventPhoto, UploadBatch
from apps.galleries.serializers import (
    AdminEventPhotoSerializer,
    BulkConfirmRequestSerializer,
    BulkPresignRequestSerializer,
    EventListSerializer,
)
from apps.galleries.services.multipart import (
    abort_multipart_upload,
    build_original_object_key,
    complete_multipart_upload,
    create_presigned_upload_plan,
)
from apps.galleries.storage import (
    S3ConfigurationError,
    delete_media_object,
    ensure_s3_configured,
)
from apps.galleries.tasks import generate_photo_derivatives

logger = logging.getLogger(__name__)


class PublicAlbumGetOrCreateSerializer(serializers.Serializer):
    slug = serializers.SlugField(max_length=120, required=False, allow_blank=True)
    code = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    name_en = serializers.CharField(max_length=200)
    name_ar = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    date_label_en = serializers.CharField(max_length=100, required=False, allow_blank=True, default="Wedding")
    date_label_ar = serializers.CharField(max_length=100, required=False, allow_blank=True, default="حفل زفاف")
    venue_en = serializers.CharField(max_length=200, required=False, allow_blank=True, default="Doha, Qatar")
    venue_ar = serializers.CharField(max_length=200, required=False, allow_blank=True, default="قطر")
    event_date = serializers.DateField(required=False, allow_null=True)
    tag_en = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    tag_ar = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    description_en = serializers.CharField(required=False, allow_blank=True, default="")
    description_ar = serializers.CharField(required=False, allow_blank=True, default="")
    watermark_enabled = serializers.BooleanField(required=False, default=True)


class PublicAlbumGetOrCreateResponseSerializer(serializers.Serializer):
    created = serializers.BooleanField()
    album = EventListSerializer()


class PublicAlbumListView(generics.ListAPIView):
    """List albums available for public no-auth bulk upload."""
    permission_classes = [permissions.AllowAny]
    serializer_class = EventListSerializer

    def get_queryset(self):
        return Event.objects.filter(is_published=True).annotate(
            photo_count=Count("photos"),
            indexed_count=Count("photos", filter=Q(photos__face_index_status="indexed")),
        )


class PublicAlbumGetOrCreateView(APIView):
    """
    Find an existing published album by slug, code, or custom name; if it cannot be found,
    create a new open album immediately with the same metadata options as admin
    (no PIN, face, or access protection). No authentication required (rate-limited by IP).
    """
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "public_bulk_upload"

    @extend_schema(
        request=PublicAlbumGetOrCreateSerializer,
        responses={
            200: OpenApiResponse(
                response=PublicAlbumGetOrCreateResponseSerializer,
                description="Existing published album found.",
            ),
            201: OpenApiResponse(
                response=PublicAlbumGetOrCreateResponseSerializer,
                description="New open album created.",
            ),
        },
    )
    def post(self, request):
        serializer = PublicAlbumGetOrCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        name_en = data["name_en"].strip()
        requested_slug = data.get("slug", "").strip()
        requested_code = data.get("code", "").strip()
        slug = (requested_slug or slugify(name_en) or f"album-{uuid.uuid4().hex[:6]}")[:120]

        published_events = Event.objects.filter(is_published=True)
        existing = published_events.filter(slug=slug).first()
        if not existing and requested_code:
            existing = published_events.filter(code__iexact=requested_code).first()
        if not existing:
            existing = published_events.filter(name_en__iexact=name_en).first()

        if existing:
            annotated = Event.objects.filter(pk=existing.pk).annotate(
                photo_count=Count("photos"),
                indexed_count=Count("photos", filter=Q(photos__face_index_status="indexed")),
            ).first()
            return Response(
                {"created": False, "album": EventListSerializer(annotated).data},
                status=status.HTTP_200_OK,
            )

        # Ensure unique slug and code
        unique_slug = slug
        counter = 1
        while Event.objects.filter(slug=unique_slug).exists():
            unique_slug = f"{slug[:110]}-{counter}"
            counter += 1

        if requested_code and not Event.objects.filter(code__iexact=requested_code).exists():
            code = requested_code
        else:
            code = f"SUH-USR-{uuid.uuid4().hex[:5].upper()}"
            while Event.objects.filter(code=code).exists():
                code = f"SUH-USR-{uuid.uuid4().hex[:5].upper()}"

        event = Event.objects.create(
            slug=unique_slug,
            code=code,
            name_en=name_en,
            name_ar=(data.get("name_ar") or name_en).strip(),
            date_label_en=data.get("date_label_en") or "Wedding",
            date_label_ar=data.get("date_label_ar") or "حفل زفاف",
            venue_en=data.get("venue_en") or "Doha, Qatar",
            venue_ar=data.get("venue_ar") or "قطر",
            event_date=data.get("event_date"),
            tag_en=data.get("tag_en", ""),
            tag_ar=data.get("tag_ar", ""),
            description_en=data.get("description_en", ""),
            description_ar=data.get("description_ar", ""),
            access_mode=Event.AccessMode.PUBLIC,
            access_pin_hash="",
            watermark_enabled=data.get("watermark_enabled", True),
            is_published=True,
        )

        annotated = Event.objects.filter(pk=event.pk).annotate(
            photo_count=Count("photos"),
            indexed_count=Count("photos", filter=Q(photos__face_index_status="indexed")),
        ).first()
        return Response(
            {"created": True, "album": EventListSerializer(annotated).data},
            status=status.HTTP_201_CREATED,
        )


class PublicBulkPresignPhotosView(APIView):
    """Authenticated bulk presign endpoint (up to 200 images, SHA-256 deduplicated, multipart for >=10 MB)."""
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "public_bulk_upload"

    @extend_schema(
        request=BulkPresignRequestSerializer,
        responses={
            200: inline_serializer(
                name="PublicBulkPresignReplayResponse",
                fields={
                    "batch_id": serializers.UUIDField(),
                    "idempotent_replay": serializers.BooleanField(),
                    "status": serializers.CharField(),
                },
            ),
            201: inline_serializer(
                name="PublicBulkPresignResponse",
                fields={
                    "batch_id": serializers.UUIDField(),
                    "event_slug": serializers.SlugField(),
                    "duplicates_skipped": serializers.IntegerField(),
                    "total_queued": serializers.IntegerField(),
                    "instructions": serializers.ListField(child=serializers.DictField()),
                },
            ),
        },
    )
    def post(self, request, slug: str):
        event = get_object_or_404(Event, slug=slug)
        serializer = BulkPresignRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data

        try:
            ensure_s3_configured(
                direct_upload_hint=f"POST /api/v1/studio/events/{event.slug}/photos/upload/"
            )
        except S3ConfigurationError as exc:
            return Response(
                {"code": exc.code, "detail": str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        idem_key = payload.get("idempotency_key") or None
        if idem_key:
            existing_batch = UploadBatch.objects.filter(idempotency_key=idem_key, event=event).first()
            if existing_batch:
                return Response(
                    {"batch_id": str(existing_batch.id), "idempotent_replay": True, "status": existing_batch.status},
                    status=status.HTTP_200_OK,
                )

        files = payload["files"]
        checksums = [f["sha256_checksum"] for f in files if f.get("sha256_checksum")]
        existing_hashes = set(
            EventPhoto.objects.filter(event=event, sha256_checksum__in=checksums)
            .exclude(face_index_status=EventPhoto.ProcessingStatus.FAILED)
            .values_list("sha256_checksum", flat=True)
        )

        total_bytes = sum(f["file_size_bytes"] for f in files)
        with transaction.atomic():
            batch = UploadBatch.objects.create(
                event=event,
                uploaded_by=request.user,
                idempotency_key=idem_key,
                source_device=payload.get("source_device", "cameraman-mobile-upload"),
                total_files=len(files),
                total_bytes=total_bytes,
                status=UploadBatch.Status.UPLOADING,
            )

            instructions = []
            duplicates_skipped = 0
            photos_to_create = []

            for f in files:
                sha = f.get("sha256_checksum", "")
                if sha and sha in existing_hashes:
                    duplicates_skipped += 1
                    instructions.append({
                        "client_id": f["client_id"],
                        "skipped": True,
                        "reason": "duplicate_sha256",
                    })
                    continue

                photo_id = uuid.uuid4()
                object_key = build_original_object_key(event.slug, f["filename"], photo_id)
                plan = create_presigned_upload_plan(
                    object_key=object_key,
                    content_type=f["content_type"],
                    file_size_bytes=f["file_size_bytes"],
                )

                photos_to_create.append(
                    EventPhoto(
                        id=photo_id,
                        event=event,
                        batch=batch,
                        original_filename=f["filename"],
                        content_type=f["content_type"],
                        file_size_bytes=f["file_size_bytes"],
                        sha256_checksum=sha,
                        original_key=object_key,
                        multipart_upload_id=plan["multipart_upload_id"],
                        sort_order=f.get("sort_order", 0),
                        face_index_status=EventPhoto.ProcessingStatus.AWAITING_UPLOAD,
                    )
                )
                instructions.append({
                    "client_id": f["client_id"],
                    "photo_id": str(photo_id),
                    "object_key": object_key,
                    "skipped": False,
                    **plan,
                })

            if photos_to_create:
                EventPhoto.objects.bulk_create(photos_to_create, batch_size=200)

        return Response(
            {
                "batch_id": str(batch.id),
                "event_slug": event.slug,
                "duplicates_skipped": duplicates_skipped,
                "total_queued": len(photos_to_create),
                "instructions": instructions,
            },
            status=status.HTTP_201_CREATED,
        )


class PublicBulkConfirmPhotosView(APIView):
    """Authenticated confirm endpoint to finalize multipart ETags and trigger async Celery processing."""
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "public_bulk_upload"

    @extend_schema(
        request=BulkConfirmRequestSerializer,
        responses={
            200: inline_serializer(
                name="PublicBulkConfirmResponse",
                fields={
                    "confirmed_count": serializers.IntegerField(),
                    "error_count": serializers.IntegerField(),
                    "confirmed_ids": serializers.ListField(child=serializers.UUIDField()),
                    "errors": serializers.ListField(child=serializers.DictField()),
                },
            ),
        },
    )
    def post(self, request, slug: str):
        event = get_object_or_404(Event, slug=slug)
        serializer = BulkConfirmRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        items = serializer.validated_data["items"]

        photo_ids = [item["photo_id"] for item in items]
        photos = {
            str(p.id): p
            for p in EventPhoto.objects.filter(id__in=photo_ids, event=event)
        }

        confirmed = []
        errors = []
        for item in items:
            pid = str(item["photo_id"])
            photo = photos.get(pid)
            if not photo:
                errors.append({"photo_id": pid, "error": "not_found"})
                continue

            try:
                if photo.multipart_upload_id and item.get("parts"):
                    complete_multipart_upload(
                        object_key=photo.original_key,
                        upload_id=photo.multipart_upload_id,
                        parts=item["parts"],
                    )
                    photo.multipart_upload_id = ""

                photo.face_index_status = EventPhoto.ProcessingStatus.PENDING
                photo.save(update_fields=["multipart_upload_id", "face_index_status"])
                generate_photo_derivatives.delay(pid)
                confirmed.append(pid)
            except Exception as exc:
                errors.append({"photo_id": pid, "error": str(exc)})

        batch_id = serializer.validated_data.get("batch_id")
        if batch_id:
            UploadBatch.objects.filter(id=batch_id, event=event).update(
                confirmed_files=len(confirmed),
                failed_files=len(errors),
                status=UploadBatch.Status.PROCESSING if confirmed else UploadBatch.Status.PARTIAL_FAILURE,
            )

        return Response({
            "confirmed_count": len(confirmed),
            "error_count": len(errors),
            "confirmed_ids": confirmed,
            "errors": errors,
        })


class PublicAlbumStatusView(APIView):
    """No-auth polling endpoint so users can see their bulk upload indexing progress."""
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        responses={
            200: inline_serializer(
                name="PublicAlbumStatusResponse",
                fields={
                    "total": serializers.IntegerField(),
                    "awaiting_upload": serializers.IntegerField(),
                    "pending": serializers.IntegerField(),
                    "processing": serializers.IntegerField(),
                    "indexed": serializers.IntegerField(),
                    "failed": serializers.IntegerField(),
                    "progress_percent": serializers.FloatField(),
                    "event_slug": serializers.SlugField(),
                },
            ),
        },
    )
    def get(self, request, slug: str):
        event = get_object_or_404(Event, slug=slug)
        counts = event.photos.aggregate(
            total=Count("id"),
            awaiting_upload=Count("id", filter=Q(face_index_status="awaiting_upload")),
            pending=Count("id", filter=Q(face_index_status="pending")),
            processing=Count("id", filter=Q(face_index_status="processing")),
            indexed=Count("id", filter=Q(face_index_status="indexed")),
            failed=Count("id", filter=Q(face_index_status="failed")),
        )
        total = counts["total"] or 1
        counts["progress_percent"] = round((counts["indexed"] / total) * 100, 1)
        counts["event_slug"] = event.slug
        return Response(counts)


@extend_schema(
    parameters=[
        OpenApiParameter(
            name="status",
            type=str,
            location=OpenApiParameter.QUERY,
            required=False,
            enum=EventPhoto.ProcessingStatus.values,
            description="Optional filter by photo processing status.",
        ),
    ],
)
class PublicAlbumPhotoListView(generics.ListAPIView):
    """Admin-only paginated list of all images inside an album."""
    permission_classes = [permissions.IsAdminUser]
    serializer_class = AdminEventPhotoSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EventPhoto.objects.none()
        event = get_object_or_404(Event, slug=self.kwargs["slug"])
        qs = EventPhoto.objects.filter(event=event)
        status_filter = self.request.query_params.get("status", "").strip()
        if status_filter:
            qs = qs.filter(face_index_status=status_filter)
        return qs


class PublicAlbumPhotoDetailView(generics.RetrieveDestroyAPIView):
    """Admin-only endpoint to view or delete a single image from an album."""
    permission_classes = [permissions.IsAdminUser]
    serializer_class = AdminEventPhotoSerializer
    lookup_url_kwarg = "photo_id"

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EventPhoto.objects.none()
        event = get_object_or_404(Event, slug=self.kwargs["slug"])
        return EventPhoto.objects.filter(event=event)

    def perform_destroy(self, instance: EventPhoto) -> None:
        if instance.multipart_upload_id:
            try:
                abort_multipart_upload(
                    object_key=instance.original_key,
                    upload_id=instance.multipart_upload_id,
                )
            except Exception as exc:
                logger.warning(
                    "Could not abort multipart upload for photo %s: %s",
                    instance.id,
                    exc,
                )

        for key in dict.fromkeys((instance.original_key, instance.preview_key, instance.thumbnail_key)):
            if not key:
                continue
            try:
                delete_media_object(key)
            except Exception as exc:
                logger.warning(
                    "Could not delete media object %s for photo %s: %s",
                    key,
                    instance.id,
                    exc,
                )

        instance.delete()
