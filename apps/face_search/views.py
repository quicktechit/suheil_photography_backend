"""Privacy-first synchronous selfie search endpoint backed by pgvector cosine distance."""
import logging
import time
from django.conf import settings
from drf_spectacular.utils import extend_schema, inline_serializer
from pgvector.django import CosineDistance
from rest_framework import permissions, serializers, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.face_search.models import FaceSearchSession, PhotoFaceEmbedding
from apps.face_search.services import (
    FaceSearchUnavailableError,
    InvalidImageError,
    extract_faces_from_bytes,
)
from apps.galleries.models import Event, EventPhoto
from apps.galleries.serializers import EventPhotoSerializer
from apps.galleries.storage import generate_presigned_download_url

logger = logging.getLogger(__name__)


class FaceSearchView(APIView):
    permission_classes = [permissions.AllowAny]
    parser_classes = [MultiPartParser, FormParser]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "face_search"

    @extend_schema(
        request={
            "multipart/form-data": inline_serializer(
                name="FaceSearchRequest",
                fields={
                    "selfie": serializers.ImageField(),
                    "event": serializers.SlugField(required=False, allow_blank=True),
                },
            ),
        },
        responses={
            200: inline_serializer(
                name="FaceSearchResponse",
                fields={
                    "matches_count": serializers.IntegerField(),
                    "threshold": serializers.FloatField(),
                    "latency_ms": serializers.IntegerField(),
                    "results": serializers.ListField(child=serializers.DictField()),
                },
            ),
        },
    )
    def post(self, request):
        t0 = time.monotonic()
        selfie_file = request.FILES.get("selfie")
        event_slug = request.data.get("event", "").strip()

        if not selfie_file:
            return Response(
                {"code": "missing_selfie", "detail": "Upload a selfie image file."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        event = None
        if event_slug:
            event = Event.objects.filter(slug=event_slug, is_published=True).first()
            if not event:
                return Response({"detail": "Event not found."}, status=status.HTTP_404_NOT_FOUND)

        # Read strictly in RAM — never persist guest selfies to disk or cloud storage
        selfie_bytes = selfie_file.read()
        try:
            faces = extract_faces_from_bytes(selfie_bytes)
        except InvalidImageError as exc:
            logger.warning("Face search rejected invalid image: %s", exc)
            FaceSearchSession.objects.create(
                event=event, status=FaceSearchSession.Status.ERROR, latency_ms=int((time.monotonic() - t0) * 1000)
            )
            return Response({"code": "invalid_image", "detail": "Unable to process image."}, status=status.HTTP_400_BAD_REQUEST)
        except FaceSearchUnavailableError as exc:
            logger.warning("Face search unavailable: %s", exc)
            FaceSearchSession.objects.create(
                event=event, status=FaceSearchSession.Status.ERROR, latency_ms=int((time.monotonic() - t0) * 1000)
            )
            return Response(
                {"code": "face_search_unavailable", "detail": str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except Exception:
            logger.exception("Unexpected error during face search.")
            FaceSearchSession.objects.create(
                event=event, status=FaceSearchSession.Status.ERROR, latency_ms=int((time.monotonic() - t0) * 1000)
            )
            return Response(
                {"code": "face_search_error", "detail": "Face search failed unexpectedly."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        if len(faces) != 1:
            session_status = (
                FaceSearchSession.Status.NO_FACE if len(faces) == 0 else FaceSearchSession.Status.MULTIPLE_FACES
            )
            FaceSearchSession.objects.create(
                event=event, status=session_status, latency_ms=int((time.monotonic() - t0) * 1000)
            )
            return Response(
                {"code": "one_face_required", "detail": "Please upload a clear photo showing exactly one face."},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        vec = faces[0]["embedding"]
        threshold = settings.FACE_COSINE_THRESHOLD

        qs = PhotoFaceEmbedding.objects.all()
        if event:
            qs = qs.filter(event=event)

        matches = (
            qs.annotate(distance=CosineDistance("embedding", vec))
            .filter(distance__lt=threshold)
            .order_by("distance")
            .values_list("photo_id", "distance")[:400]
        )

        # Deduplicate keeping best similarity score per photo
        best_by_photo: dict = {}
        for photo_id, dist in matches:
            if photo_id not in best_by_photo or dist < best_by_photo[photo_id]:
                best_by_photo[photo_id] = float(dist)

        photos = EventPhoto.objects.filter(id__in=best_by_photo.keys()).select_related("event")
        serialized = EventPhotoSerializer(photos, many=True).data
        for item in serialized:
            photo_obj = next(p for p in photos if str(p.id) == item["id"])
            item["similarity"] = round(1.0 - best_by_photo[photo_obj.id], 4)
            item["download_url"] = generate_presigned_download_url(photo_obj.original_key, filename=photo_obj.original_filename)

        serialized.sort(key=lambda x: x["similarity"], reverse=True)
        latency_ms = int((time.monotonic() - t0) * 1000)
        FaceSearchSession.objects.create(
            event=event,
            matches_count=len(serialized),
            status=FaceSearchSession.Status.SUCCESS,
            latency_ms=latency_ms,
        )

        return Response({
            "matches_count": len(serialized),
            "threshold": threshold,
            "latency_ms": latency_ms,
            "results": serialized,
        })
