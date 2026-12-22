"""Pytest verification covering direct cameraman uploads, bulk presign strategy, and OpenAPI docs."""
import io
import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient
from apps.galleries.models import Event, EventPhoto, UploadBatch


def _make_jpeg_bytes(color=(120, 40, 80), size=(64, 48)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.mark.django_db
def test_bulk_presign_selects_multipart_for_large_files(monkeypatch):
    user = get_user_model().objects.create_user(username="photographer", password="secret")
    event = Event.objects.create(slug="test-wedding", code="SUH-T1", name_en="Test Wedding", name_ar="تجربة")

    # Stub S3 calls so tests run offline without AWS credentials
    class FakeS3:
        def generate_presigned_url(self, op, Params, ExpiresIn):
            return f"https://r2.example/{Params['Key']}?op={op}&part={Params.get('PartNumber', 0)}"

        def create_multipart_upload(self, **kwargs):
            return {"UploadId": "mp-test-123"}

    monkeypatch.setattr("apps.galleries.services.multipart.get_s3_client", lambda: FakeS3())

    client = APIClient()
    client.force_authenticate(user=user)

    resp = client.post(
        f"/api/v1/studio/events/{event.slug}/photos/presign/",
        data={
            "source_device": "iPhone 16 Pro Uploader",
            "idempotency_key": "batch-001",
            "files": [
                {
                    "client_id": "img-1",
                    "filename": "small.jpg",
                    "content_type": "image/jpeg",
                    "file_size_bytes": 4 * 1024 * 1024,
                    "sha256_checksum": "a" * 64,
                },
                {
                    "client_id": "img-2",
                    "filename": "large-raw.dng",
                    "content_type": "image/x-adobe-dng",
                    "file_size_bytes": 24 * 1024 * 1024,
                    "sha256_checksum": "b" * 64,
                },
            ],
        },
        format="json",
    )
    assert resp.status_code == 201
    by_id = {item["client_id"]: item for item in resp.data["instructions"]}
    assert by_id["img-1"]["mode"] == "single_put"
    assert by_id["img-2"]["mode"] == "multipart"
    assert by_id["img-2"]["part_count"] == 3  # 24 MB / 8 MB parts


@pytest.mark.django_db
def test_direct_upload_requires_login_and_skips_batch(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    settings.USE_S3_STORAGE = False
    settings.CELERY_TASK_ALWAYS_EAGER = True

    event = Event.objects.create(slug="direct-wedding", code="SUH-D1", name_en="Direct Wedding", name_ar="مباشر")
    img_bytes_1 = _make_jpeg_bytes(color=(10, 20, 30))
    img_bytes_2 = _make_jpeg_bytes(color=(200, 100, 50))

    client = APIClient()
    # Unauthenticated cameraman is rejected
    unauth_resp = client.post(
        f"/api/v1/studio/events/{event.slug}/photos/upload/",
        data={"files": [SimpleUploadedFile("shot1.jpg", img_bytes_1, content_type="image/jpeg")]},
        format="multipart",
    )
    assert unauth_resp.status_code == 401

    # Logged-in cameraman uploads multiple files directly under the album without any batch
    cameraman = get_user_model().objects.create_user(username="cameraman1", password="secret")
    client.force_authenticate(user=cameraman)

    resp = client.post(
        f"/api/v1/studio/events/{event.slug}/photos/upload/",
        data={
            "files": [
                SimpleUploadedFile("shot1.jpg", img_bytes_1, content_type="image/jpeg"),
                SimpleUploadedFile("shot2.jpg", img_bytes_2, content_type="image/jpeg"),
                SimpleUploadedFile("bad.txt", b"not an image", content_type="text/plain"),
            ],
            "is_cover": "true",
            "sort_order": "5",
        },
        format="multipart",
    )
    assert resp.status_code == 201
    assert resp.data["event_slug"] == event.slug
    assert resp.data["uploaded_count"] == 2
    assert resp.data["duplicates_skipped"] == 0
    assert resp.data["error_count"] == 1
    assert UploadBatch.objects.count() == 0

    photos = list(EventPhoto.objects.filter(event=event).order_by("sort_order"))
    assert len(photos) == 2
    assert all(p.batch_id is None for p in photos)
    assert photos[0].is_cover is True
    assert photos[1].is_cover is False
    assert photos[0].sort_order == 5
    assert photos[1].sort_order == 6
    assert photos[0].preview_key != ""
    assert photos[0].thumbnail_key != ""
    assert (tmp_path / photos[0].original_key).exists()
    assert (tmp_path / photos[0].preview_key).exists()
    assert (tmp_path / photos[0].thumbnail_key).exists()

    # Re-uploading the exact same image is skipped cleanly
    dup_resp = client.post(
        f"/api/v1/studio/events/{event.slug}/photos/upload/",
        data={"files": [SimpleUploadedFile("shot1-copy.jpg", img_bytes_1, content_type="image/jpeg")]},
        format="multipart",
    )
    assert dup_resp.status_code == 200
    assert dup_resp.data["uploaded_count"] == 0
    assert dup_resp.data["duplicates_skipped"] == 1


@pytest.mark.django_db
def test_public_album_get_or_create_custom_name_and_auth_required_for_upload(monkeypatch):
    class FakeS3:
        def generate_presigned_url(self, op, Params, ExpiresIn):
            return f"https://r2.example/{Params['Key']}?op={op}"

    monkeypatch.setattr("apps.galleries.services.multipart.get_s3_client", lambda: FakeS3())

    client = APIClient()

    # Any protection fields (PIN, face_only, access_mode) are ignored and album is always public
    create_resp = client.post(
        "/api/v1/public/albums/get-or-create/",
        data={
            "name_en": "Custom Cameraman Album",
            "name_ar": "ألبوم المصور",
            "date_label_en": "Reception",
            "tag_en": "VIP",
            "description_en": "Uploaded from field camera",
            "access_mode": "pin_protected",
            "access_pin": "1234",
            "watermark_enabled": False,
        },
        format="json",
    )
    assert create_resp.status_code == 201
    assert create_resp.data["created"] is True
    album_data = create_resp.data["album"]
    assert album_data["name_en"] == "Custom Cameraman Album"
    assert album_data["access_mode"] == Event.AccessMode.PUBLIC
    assert album_data["watermark_enabled"] is False
    assert album_data["is_published"] is True

    event = Event.objects.get(slug=album_data["slug"])
    assert event.access_mode == Event.AccessMode.PUBLIC
    assert event.access_pin_hash == ""

    # Repeating with the same custom name returns the existing album
    reuse_resp = client.post(
        "/api/v1/public/albums/get-or-create/",
        data={"name_en": "custom cameraman album"},
        format="json",
    )
    assert reuse_resp.status_code == 200
    assert reuse_resp.data["created"] is False
    assert reuse_resp.data["album"]["slug"] == event.slug

    presign_payload = {
        "files": [
            {
                "client_id": "cam-1",
                "filename": "shot.jpg",
                "content_type": "image/jpeg",
                "file_size_bytes": 1024 * 1024,
                "sha256_checksum": "c" * 64,
            }
        ]
    }
    # Legacy presign endpoint now requires login too
    unauth_presign = client.post(
        f"/api/v1/public/albums/{event.slug}/photos/presign/",
        data=presign_payload,
        format="json",
    )
    assert unauth_presign.status_code == 401

    user = get_user_model().objects.create_user(username="cam_auth", password="secret")
    client.force_authenticate(user=user)
    presign_resp = client.post(
        f"/api/v1/public/albums/{event.slug}/photos/presign/",
        data=presign_payload,
        format="json",
    )
    assert presign_resp.status_code == 201
    assert presign_resp.data["event_slug"] == event.slug
    assert presign_resp.data["total_queued"] == 1


@pytest.mark.django_db
def test_studio_admin_album_creation_and_update_have_no_protection():
    user = get_user_model().objects.create_user(username="admin", password="secret")
    client = APIClient()
    client.force_authenticate(user=user)

    create_resp = client.post(
        "/api/v1/studio/events/",
        data={
            "name_en": "Admin Open Album",
            "access_mode": "face_only",
            "access_pin": "9999",
        },
        format="json",
    )
    assert create_resp.status_code == 201
    event = Event.objects.get(slug=create_resp.data["slug"])
    assert event.access_mode == Event.AccessMode.PUBLIC
    assert event.access_pin_hash == ""

    patch_resp = client.patch(
        f"/api/v1/studio/events/{event.slug}/",
        data={"access_mode": "pin_protected", "access_pin": "4321"},
        format="json",
    )
    assert patch_resp.status_code == 200
    event.refresh_from_db()
    assert event.access_mode == Event.AccessMode.PUBLIC
    assert event.access_pin_hash == ""


@pytest.mark.django_db
def test_public_upload_endpoints_expose_request_body_in_openapi_schema():
    client = APIClient()
    resp = client.get("/api/schema/", {"format": "json"})
    assert resp.status_code == 200
    schema = resp.json()

    get_or_create_op = schema["paths"]["/api/v1/public/albums/get-or-create/"]["post"]
    assert "requestBody" in get_or_create_op
    assert get_or_create_op["tags"] == ["v1"]
    req_schema_ref = get_or_create_op["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    req_schema_name = req_schema_ref.rsplit("/", 1)[-1]
    req_schema = schema["components"]["schemas"][req_schema_name]
    assert req_schema["required"] == ["name_en"]
    assert "access_mode" not in req_schema["properties"]
    assert "access_pin" not in req_schema["properties"]

    direct_upload_op = schema["paths"]["/api/v1/studio/events/{slug}/photos/upload/"]["post"]
    assert "requestBody" in direct_upload_op
    assert direct_upload_op["tags"] == ["v1"]
    assert "multipart/form-data" in direct_upload_op["requestBody"]["content"]

    presign_op = schema["paths"]["/api/v1/public/albums/{slug}/photos/presign/"]["post"]
    assert "requestBody" in presign_op
    confirm_op = schema["paths"]["/api/v1/public/albums/{slug}/photos/confirm/"]["post"]
    assert "requestBody" in confirm_op
