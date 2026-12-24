"""Studio JWT-protected endpoints for album CRUD, package CRUD, bookings, and uploads."""
import hashlib
import mimetypes
import uuid
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils.text import slugify
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import generics, permissions, serializers, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.bookings.models import BookingInquiry, Package
from apps.bookings.serializers import BookingInquirySerializer, PackageSerializer
from apps.galleries.models import Event, EventPhoto, UploadBatch
from apps.galleries.serializers import (
    BulkConfirmRequestSerializer,
    BulkPresignRequestSerializer,
    EventListSerializer,
    EventPhotoSerializer,
    UploadBatchSerializer,
)
from apps.galleries.services.multipart import (
    build_original_object_key,
    complete_multipart_upload,
    create_presigned_upload_plan,
)
from apps.galleries.storage import (
    ImgBBStorageError,
    S3ConfigurationError,
    ensure_s3_configured,
    save_media_bytes,
)
from apps.galleries.tasks import generate_photo_derivatives


class DirectPhotoUploadSerializer(serializers.Serializer):
    files = serializers.ListField(
        child=serializers.FileField(),
        allow_empty=False,
        help_text="One or more image files uploaded directly under the album (no batch needed).",
    )
    sort_order = serializers.IntegerField(min_value=0, required=False, default=0)
    is_cover = serializers.BooleanField(required=False, default=False)


class StudioEventWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Event
        fields = [
            "id", "slug", "code", "name_en", "name_ar",
            "date_label_en", "date_label_ar", "event_date",
            "venue_en", "venue_ar", "tag_en", "tag_ar",
            "description_en", "description_ar",
            "watermark_enabled", "is_published",
        ]
        extra_kwargs = {
            "slug": {"required": False},
            "code": {"required": False},
            "name_ar": {"required": False, "allow_blank": True},
        }

    def create(self, validated_data):
        if not validated_data.get("slug"):
            base_slug = slugify(validated_data["name_en"]) or f"event-{uuid.uuid4().hex[:6]}"
            slug = base_slug
            idx = 1
            while Event.objects.filter(slug=slug).exists():
                slug = f"{base_slug}-{idx}"
                idx += 1
            validated_data["slug"] = slug
        if not validated_data.get("code"):
            validated_data["code"] = f"SUH-EV-{uuid.uuid4().hex[:4].upper()}"
        if not validated_data.get("name_ar"):
            validated_data["name_ar"] = validated_data["name_en"]

        validated_data["access_mode"] = Event.AccessMode.PUBLIC
        validated_data["access_pin_hash"] = ""
        return Event.objects.create(**validated_data)

    def update(self, instance, validated_data):
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.access_mode = Event.AccessMode.PUBLIC
        instance.access_pin_hash = ""
        instance.save()
        return instance


class StudioPackageWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Package
        fields = [
            "id", "slug", "name_en", "name_ar", "tag_en", "tag_ar",
            "price_qar", "is_featured", "items_en", "items_ar",
            "sort_order", "is_active",
        ]
        extra_kwargs = {
            "slug": {"required": False},
            "name_ar": {"required": False, "allow_blank": True},
        }

    def create(self, validated_data):
        if not validated_data.get("slug"):
            base_slug = slugify(validated_data["name_en"]) or f"pkg-{uuid.uuid4().hex[:4]}"
            slug = base_slug
            idx = 1
            while Package.objects.filter(slug=slug).exists():
                slug = f"{base_slug}-{idx}"
                idx += 1
            validated_data["slug"] = slug
        if not validated_data.get("name_ar"):
            validated_data["name_ar"] = validated_data["name_en"]
        return super().create(validated_data)


class StudioEventListCreateView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_serializer_class(self):
        return StudioEventWriteSerializer if self.request.method == "POST" else EventListSerializer

    def get_queryset(self):
        return Event.objects.annotate(
            photo_count=Count("photos"),
            indexed_count=Count("photos", filter=Q(photos__face_index_status="indexed")),
        )


class StudioEventDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = "slug"

    def get_serializer_class(self):
        return StudioEventWriteSerializer if self.request.method in ("PUT", "PATCH") else EventListSerializer

    def get_queryset(self):
        return Event.objects.annotate(
            photo_count=Count("photos"),
            indexed_count=Count("photos", filter=Q(photos__face_index_status="indexed")),
        )


class StudioPackageListCreateView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]
    queryset = Package.objects.all().order_by("sort_order", "price_qar")

    def get_serializer_class(self):
        return StudioPackageWriteSerializer if self.request.method == "POST" else PackageSerializer


class StudioPackageDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated]
    queryset = Package.objects.all()
    serializer_class = StudioPackageWriteSerializer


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
class StudioEventPhotoListView(generics.ListAPIView):
    """Authenticated paginated list of all photos uploaded inside an album (published or draft)."""
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = EventPhotoSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return EventPhoto.objects.none()
        event = get_object_or_404(Event, slug=self.kwargs["slug"])
        qs = EventPhoto.objects.filter(event=event)
        status_filter = self.request.query_params.get("status", "").strip()
        if status_filter:
            qs = qs.filter(face_index_status=status_filter)
        return qs


class StudioDirectUploadPhotosView(APIView):
    """
    Authenticated cameraman direct upload endpoint.
    Uploads one or more image files straight to the server under an album (Event)
    with no UploadBatch required.
    """
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        request={"multipart/form-data": DirectPhotoUploadSerializer},
        responses={
            200: inline_serializer(
                name="StudioDirectUploadSkippedResponse",
                fields={
                    "event_slug": serializers.SlugField(),
                    "uploaded_count": serializers.IntegerField(),
                    "duplicates_skipped": serializers.IntegerField(),
                    "error_count": serializers.IntegerField(),
                    "photos": EventPhotoSerializer(many=True),
                    "duplicates": serializers.ListField(child=serializers.DictField()),
                    "errors": serializers.ListField(child=serializers.DictField()),
                },
            ),
            201: inline_serializer(
                name="StudioDirectUploadResponse",
                fields={
                    "event_slug": serializers.SlugField(),
                    "uploaded_count": serializers.IntegerField(),
                    "duplicates_skipped": serializers.IntegerField(),
                    "error_count": serializers.IntegerField(),
                    "photos": EventPhotoSerializer(many=True),
                    "duplicates": serializers.ListField(child=serializers.DictField()),
                    "errors": serializers.ListField(child=serializers.DictField()),
                },
            ),
        },
    )
    def post(self, request, slug: str):
        event = get_object_or_404(Event, slug=slug)
        uploaded_files = request.FILES.getlist("files") or request.FILES.getlist("file")
        if not uploaded_files:
            return Response(
                {"detail": "No image files provided. Send file(s) using the 'files' form field."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            base_sort_order = max(0, int(request.data.get("sort_order", 0)))
        except (TypeError, ValueError):
            base_sort_order = 0
        mark_cover = str(request.data.get("is_cover", "")).lower() in ("true", "1", "yes")

        existing_hashes = set(
            EventPhoto.objects.filter(event=event)
            .exclude(sha256_checksum="")
            .values_list("sha256_checksum", flat=True)
        )

        created_photos: list[EventPhoto] = []
        duplicates: list[dict] = []
        errors: list[dict] = []

        for idx, upload in enumerate(uploaded_files):
            filename = upload.name or f"photo-{idx + 1}.jpg"
            raw_content_type = (getattr(upload, "content_type", "") or "").lower().strip()
            if not raw_content_type or raw_content_type == "application/octet-stream":
                guessed, _ = mimetypes.guess_type(filename)
                raw_content_type = (guessed or "").lower()

            if raw_content_type not in settings.ALLOWED_IMAGE_CONTENT_TYPES:
                errors.append({
                    "filename": filename,
                    "error": f"Unsupported image content type: {raw_content_type or 'unknown'}",
                })
                continue

            if upload.size > settings.MAX_IMAGE_UPLOAD_BYTES:
                limit_mb = settings.MAX_IMAGE_UPLOAD_BYTES // (1024 * 1024)
                errors.append({"filename": filename, "error": f"File exceeds {limit_mb} MB limit."})
                continue

            raw_bytes = upload.read()
            sha = hashlib.sha256(raw_bytes).hexdigest()
            if sha in existing_hashes:
                duplicates.append({"filename": filename, "reason": "duplicate_sha256"})
                continue

            photo_id = uuid.uuid4()
            object_key = build_original_object_key(event.slug, filename, photo_id)
            try:
                stored_key = save_media_bytes(object_key, raw_bytes, content_type=raw_content_type)
            except ImgBBStorageError as exc:
                errors.append({"filename": filename, "error": str(exc)})
                continue

            set_as_cover = mark_cover and idx == 0
            if set_as_cover:
                EventPhoto.objects.filter(event=event, is_cover=True).update(is_cover=False)

            photo = EventPhoto.objects.create(
                id=photo_id,
                event=event,
                batch=None,
                original_filename=filename[:255],
                content_type=raw_content_type,
                file_size_bytes=len(raw_bytes),
                sha256_checksum=sha,
                original_key=stored_key,
                sort_order=base_sort_order + idx,
                is_cover=set_as_cover,
                face_index_status=EventPhoto.ProcessingStatus.PENDING,
            )
            existing_hashes.add(sha)

            generate_photo_derivatives.delay(str(photo.id))
            photo.refresh_from_db()
            created_photos.append(photo)

        payload = {
            "event_slug": event.slug,
            "uploaded_count": len(created_photos),
            "duplicates_skipped": len(duplicates),
            "error_count": len(errors),
            "photos": EventPhotoSerializer(created_photos, many=True).data,
            "duplicates": duplicates,
            "errors": errors,
        }
        if created_photos:
            return Response(payload, status=status.HTTP_201_CREATED)
        if duplicates and not errors:
            return Response(payload, status=status.HTTP_200_OK)
        return Response(payload, status=status.HTTP_400_BAD_REQUEST)


class BulkPresignPhotosView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "bulk_presign"

    @extend_schema(
        request=BulkPresignRequestSerializer,
        responses={
            200: inline_serializer(
                name="StudioBulkPresignReplayResponse",
                fields={
                    "batch_id": serializers.UUIDField(),
                    "idempotent_replay": serializers.BooleanField(),
                    "status": serializers.CharField(),
                },
            ),
            201: inline_serializer(
                name="StudioBulkPresignResponse",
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
                source_device=payload.get("source_device", "mobile-app"),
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


class BulkConfirmPhotosView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        request=BulkConfirmRequestSerializer,
        responses={
            200: inline_serializer(
                name="StudioBulkConfirmResponse",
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


class EventIndexStatusView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(
        responses={
            200: inline_serializer(
                name="EventIndexStatusResponse",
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


class StudioBatchListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = UploadBatchSerializer
    queryset = UploadBatch.objects.select_related("event")[:50]


class StudioBookingListUpdateView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = BookingInquirySerializer
    queryset = BookingInquiry.objects.all()


class StudioBookingDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = BookingInquirySerializer
    queryset = BookingInquiry.objects.all()
