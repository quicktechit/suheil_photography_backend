"""Tests for /api/v1/face-search/ error classification and runtime handling."""
import io
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient

from apps.face_search.models import FaceSearchSession
from apps.face_search.services import (
    FaceSearchUnavailableError,
    InvalidImageError,
    _bbox_iou,
    _deduplicate_faces,
    _flatten_nested_model_dir,
    extract_faces_from_bytes,
)
from apps.galleries.models import Event


def _make_jpeg_bytes(color=(120, 40, 80), size=(64, 48)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.mark.django_db
def test_face_search_missing_selfie_returns_400():
    client = APIClient()
    resp = client.post("/api/v1/face-search/", data={}, format="multipart")
    assert resp.status_code == 400
    assert resp.data["code"] == "missing_selfie"


@pytest.mark.django_db
def test_face_search_invalid_image_returns_400():
    event = Event.objects.create(
        slug="invalid-img-event",
        code="SUH-FS1",
        name_en="Invalid Img Event",
        name_ar="تجربة",
    )
    client = APIClient()
    resp = client.post(
        "/api/v1/face-search/",
        data={
            "event": event.slug,
            "selfie": SimpleUploadedFile("bad.jpg", b"not-a-real-image", content_type="image/jpeg"),
        },
        format="multipart",
    )
    assert resp.status_code == 400
    assert resp.data["code"] == "invalid_image"
    assert FaceSearchSession.objects.filter(event=event, status=FaceSearchSession.Status.ERROR).count() == 1


@pytest.mark.django_db
def test_face_search_unavailable_returns_503(monkeypatch):
    event = Event.objects.create(
        slug="unavailable-event",
        code="SUH-FS2",
        name_en="Unavailable Event",
        name_ar="تجربة",
    )

    def _raise_unavailable():
        raise FaceSearchUnavailableError("insightface is not installed.")

    monkeypatch.setattr("apps.face_search.services.get_face_app", _raise_unavailable)

    client = APIClient()
    resp = client.post(
        "/api/v1/face-search/",
        data={
            "event": event.slug,
            "selfie": SimpleUploadedFile("selfie.jpg", _make_jpeg_bytes(), content_type="image/jpeg"),
        },
        format="multipart",
    )
    assert resp.status_code == 503
    assert resp.data["code"] == "face_search_unavailable"
    assert FaceSearchSession.objects.filter(event=event, status=FaceSearchSession.Status.ERROR).count() == 1


@pytest.mark.django_db
def test_face_search_unexpected_error_returns_500(monkeypatch):
    def _boom(_raw_bytes):
        raise RuntimeError("unexpected failure")

    monkeypatch.setattr("apps.face_search.views.extract_faces_from_bytes", _boom)

    client = APIClient()
    resp = client.post(
        "/api/v1/face-search/",
        data={
            "selfie": SimpleUploadedFile("selfie.jpg", _make_jpeg_bytes(), content_type="image/jpeg"),
        },
        format="multipart",
    )
    assert resp.status_code == 500
    assert resp.data["code"] == "face_search_error"


def test_extract_faces_rejects_empty_and_corrupt_bytes():
    with pytest.raises(InvalidImageError):
        extract_faces_from_bytes(b"")
    with pytest.raises(InvalidImageError):
        extract_faces_from_bytes(b"not-an-image")


def test_deduplicate_faces_merges_overlapping_scales_and_keeps_distinct():
    box_low = [10.0, 10.0, 110.0, 110.0]
    box_high = [12.0, 12.0, 112.0, 112.0]
    box_other = [200.0, 10.0, 260.0, 70.0]
    f_low = {"embedding": [0.1], "bbox": box_low, "confidence": 0.62}
    f_high = {"embedding": [0.2], "bbox": box_high, "confidence": 0.89}
    f_other = {"embedding": [0.3], "bbox": box_other, "confidence": 0.71}

    assert _bbox_iou(box_low, box_high) > 0.45
    assert _bbox_iou(box_low, box_other) == 0.0

    deduped = _deduplicate_faces([f_low, f_other, f_high])
    assert len(deduped) == 2
    assert deduped[0]["confidence"] == 0.89
    assert deduped[1]["confidence"] == 0.71


def test_flatten_nested_model_dir(tmp_path):
    nested = tmp_path / "models" / "antelopev2" / "antelopev2"
    nested.mkdir(parents=True)
    onnx_file = nested / "scrfd_10g_bnkps.onnx"
    onnx_file.write_bytes(b"fake")

    assert _flatten_nested_model_dir("antelopev2", root=str(tmp_path)) is True
    assert (tmp_path / "models" / "antelopev2" / "scrfd_10g_bnkps.onnx").exists()
    assert not nested.exists()
    # Calling again is a safe no-op
    assert _flatten_nested_model_dir("antelopev2", root=str(tmp_path)) is False

