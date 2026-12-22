"""Public gallery views and PIN verification endpoints."""
from django.core import signing
from django.db.models import Count, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import generics, permissions, serializers, status
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.galleries.models import Event, EventPhoto
from apps.galleries.serializers import EventDetailSerializer, EventListSerializer
from apps.galleries.storage import generate_presigned_download_url


def _annotate_event_qs(qs):
    cover_subquery = (
        EventPhoto.objects.filter(event=OuterRef("pk"), is_cover=True)
        .values("thumbnail_key")[:1]
    )
    return qs.annotate(
        photo_count=Count("photos", filter=Q(photos__face_index_status__in=["pending", "processing", "indexed"])),
        indexed_count=Count("photos", filter=Q(photos__face_index_status="indexed")),
        cover_photo_key=Subquery(cover_subquery),
    )


class EventListView(generics.ListAPIView):
    permission_classes = [permissions.AllowAny]
    serializer_class = EventListSerializer

    def get_queryset(self):
        qs = _annotate_event_qs(Event.objects.filter(is_published=True))
        q = self.request.query_params.get("q", "").strip()
        if q:
            qs = qs.filter(
                Q(name_en__icontains=q)
                | Q(name_ar__icontains=q)
                | Q(code__icontains=q)
                | Q(venue_en__icontains=q)
                | Q(venue_ar__icontains=q)
                | Q(tag_en__icontains=q)
            )
        return qs


class EventDetailView(generics.RetrieveAPIView):
    permission_classes = [permissions.AllowAny]
    serializer_class = EventDetailSerializer
    lookup_field = "slug"

    def get_queryset(self):
        return _annotate_event_qs(Event.objects.filter(is_published=True))

    def retrieve(self, request, *args, **kwargs):
        event = self.get_object()
        if event.access_mode == Event.AccessMode.FACE_ONLY:
            # Never leak unmatched guest photos for face-only weddings
            data = EventListSerializer(event).data
            data["photos"] = []
            data["face_search_required"] = True
            return Response(data)

        if event.access_mode == Event.AccessMode.PIN_PROTECTED:
            token = request.headers.get("X-Event-Token", "")
            if not _verify_event_token(token, event.slug):
                return Response(
                    {"code": "pin_required", "detail": "Valid event PIN token required."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        return Response(self.get_serializer(event).data)


class VerifyEventPinView(APIView):
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "pin_verify"

    @extend_schema(
        request=inline_serializer(
            name="VerifyEventPinRequest",
            fields={"pin": serializers.CharField()},
        ),
        responses={
            200: inline_serializer(
                name="VerifyEventPinResponse",
                fields={
                    "event_token": serializers.CharField(),
                    "expires_in": serializers.IntegerField(),
                },
            ),
        },
    )
    def post(self, request, slug: str):
        event = get_object_or_404(Event, slug=slug, is_published=True)
        pin = str(request.data.get("pin", "")).strip()
        if not event.check_pin(pin):
            return Response({"code": "invalid_pin", "detail": "Incorrect PIN."}, status=status.HTTP_403_FORBIDDEN)
        token = signing.dumps({"slug": event.slug}, salt="suhail-event-pin")
        return Response({"event_token": token, "expires_in": 14400})


class PhotoDownloadView(APIView):
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        responses={
            200: inline_serializer(
                name="PhotoDownloadResponse",
                fields={
                    "photo_id": serializers.UUIDField(),
                    "filename": serializers.CharField(),
                    "download_url": serializers.URLField(),
                    "expires_in_seconds": serializers.IntegerField(),
                },
            ),
        },
    )
    def get(self, request, slug: str, photo_id: str):
        event = get_object_or_404(Event, slug=slug, is_published=True)
        photo = get_object_or_404(EventPhoto, id=photo_id, event=event)
        signed_url = generate_presigned_download_url(
            photo.original_key,
            filename=photo.original_filename,
        )
        return Response({
            "photo_id": str(photo.id),
            "filename": photo.original_filename,
            "download_url": signed_url,
            "expires_in_seconds": 900,
        })


def _verify_event_token(token: str, expected_slug: str) -> bool:
    if not token:
        return False
    try:
        payload = signing.loads(token, salt="suhail-event-pin", max_age=14400)
        return payload.get("slug") == expected_slug
    except signing.BadSignature:
        return False
