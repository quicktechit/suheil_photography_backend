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
def test_bulk_presign_selects_multipart_for_large_files(settings, monkeypatch):
    settings.USE_IMGBB_STORAGE = False
    settings.USE_S3_STORAGE = True
    settings.AWS_S3_ENDPOINT_URL = "https://r2.example"
    settings.AWS_ACCESS_KEY_ID = "test-access-key"
    settings.AWS_SECRET_ACCESS_KEY = "test-secret-key"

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
    settings.USE_IMGBB_STORAGE = False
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
def test_public_album_get_or_create_custom_name_and_auth_required_for_upload(settings, monkeypatch):
    settings.USE_IMGBB_STORAGE = False
    settings.USE_S3_STORAGE = True
    settings.AWS_S3_ENDPOINT_URL = "https://r2.example"
    settings.AWS_ACCESS_KEY_ID = "test-access-key"
    settings.AWS_SECRET_ACCESS_KEY = "test-secret-key"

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


@pytest.mark.django_db
def test_bulk_presign_returns_503_when_s3_disabled_or_endpoint_invalid(settings):
    settings.USE_IMGBB_STORAGE = False
    user = get_user_model().objects.create_user(username="cam_s3_check", password="secret")
    event = Event.objects.create(slug="test", code="SUH-S3", name_en="Test", name_ar="تجربة")

    client = APIClient()
    client.force_authenticate(user=user)
    payload = {
        "files": [
            {
                "client_id": "img-1",
                "filename": "photo.jpg",
                "content_type": "image/jpeg",
                "file_size_bytes": 1024 * 1024,
                "sha256_checksum": "d" * 64,
            }
        ]
    }

    settings.USE_S3_STORAGE = False
    settings.AWS_S3_ENDPOINT_URL = "https://<account-id>.r2.cloudflarestorage.com"
    for url in (
        f"/api/v1/studio/events/{event.slug}/photos/presign/",
        f"/api/v1/public/albums/{event.slug}/photos/presign/",
    ):
        resp = client.post(url, data=payload, format="json")
        assert resp.status_code == 503
        assert resp.data["code"] == "s3_storage_disabled"
    assert UploadBatch.objects.count() == 0
    assert EventPhoto.objects.count() == 0

    settings.USE_S3_STORAGE = True
    settings.AWS_S3_ENDPOINT_URL = "https://<account-id>.r2.cloudflarestorage.com"
    for url in (
        f"/api/v1/studio/events/{event.slug}/photos/presign/",
        f"/api/v1/public/albums/{event.slug}/photos/presign/",
    ):
        resp = client.post(url, data=payload, format="json")
        assert resp.status_code == 503
        assert resp.data["code"] == "invalid_s3_endpoint"
    assert UploadBatch.objects.count() == 0
    assert EventPhoto.objects.count() == 0

    settings.AWS_S3_ENDPOINT_URL = "https://r2.example"
    settings.AWS_ACCESS_KEY_ID = "your-r2-or-s3-access-key"
    settings.AWS_SECRET_ACCESS_KEY = "your-r2-or-s3-secret-key"
    resp = client.post(f"/api/v1/studio/events/{event.slug}/photos/presign/", data=payload, format="json")
    assert resp.status_code == 503
    assert resp.data["code"] == "invalid_s3_credentials"
    assert UploadBatch.objects.count() == 0
    assert EventPhoto.objects.count() == 0


@pytest.mark.django_db
def test_direct_upload_uses_imgbb_when_enabled(settings, monkeypatch):
    import json
    from apps.galleries.storage import generate_presigned_download_url

    settings.USE_IMGBB_STORAGE = True
    settings.USE_S3_STORAGE = False
    settings.IMGBB_API_KEY = "unit-test-key"
    settings.CELERY_TASK_ALWAYS_EAGER = True

    img_bytes = _make_jpeg_bytes(color=(30, 90, 150))
    uploaded_urls = [
        "https://i.ibb.co/aaa111/original.jpg",
        "https://i.ibb.co/bbb222/preview.webp",
        "https://i.ibb.co/ccc333/thumb.webp",
    ]
    calls = []

    class FakeResponse:
        def __init__(self, body: bytes):
            self._body = body

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    def fake_urlopen(req, timeout=60):
        calls.append((req.full_url, req.get_method()))
        if req.get_method() == "POST":
            idx = len([c for c in calls if c[1] == "POST"]) - 1
            return FakeResponse(json.dumps({
                "success": True,
                "status": 200,
                "data": {"url": uploaded_urls[idx]},
            }).encode("utf-8"))
        return FakeResponse(img_bytes)

    monkeypatch.setattr("apps.galleries.storage.urlopen", fake_urlopen)

    event = Event.objects.create(slug="imgbb-wedding", code="SUH-BB1", name_en="ImgBB Wedding", name_ar="تجربة")
    user = get_user_model().objects.create_user(username="cam_imgbb", password="secret")
    client = APIClient()
    client.force_authenticate(user=user)

    # Presign explains that ImgBB uses direct upload instead
    presign_resp = client.post(
        f"/api/v1/studio/events/{event.slug}/photos/presign/",
        data={
            "files": [
                {
                    "client_id": "img-1",
                    "filename": "shot.jpg",
                    "content_type": "image/jpeg",
                    "file_size_bytes": 1024,
                }
            ]
        },
        format="json",
    )
    assert presign_resp.status_code == 503
    assert presign_resp.data["code"] == "imgbb_presign_unsupported"

    # Direct upload stores original + preview + thumbnail on ImgBB
    resp = client.post(
        f"/api/v1/studio/events/{event.slug}/photos/upload/",
        data={"files": [SimpleUploadedFile("shot.jpg", img_bytes, content_type="image/jpeg")]},
        format="multipart",
    )
    assert resp.status_code == 201
    assert resp.data["uploaded_count"] == 1
    photo = EventPhoto.objects.get(event=event)
    assert photo.original_key == uploaded_urls[0]
    assert photo.preview_key == uploaded_urls[1]
    assert photo.thumbnail_key == uploaded_urls[2]
    assert resp.data["photos"][0]["preview_url"] == uploaded_urls[1]
    assert resp.data["photos"][0]["thumbnail_url"] == uploaded_urls[2]
    assert generate_presigned_download_url(photo.original_key) == uploaded_urls[0]

    # Files larger than ImgBB's 32 MB limit return a clear per-file error
    settings.IMGBB_MAX_UPLOAD_BYTES = 10
    big_resp = client.post(
        f"/api/v1/studio/events/{event.slug}/photos/upload/",
        data={"files": [SimpleUploadedFile("big.jpg", _make_jpeg_bytes(color=(1, 2, 3)), content_type="image/jpeg")]},
        format="multipart",
    )
    assert big_resp.status_code == 400
    assert big_resp.data["uploaded_count"] == 0
    assert big_resp.data["error_count"] == 1
    assert "ImgBB" in big_resp.data["errors"][0]["error"]


@pytest.mark.django_db
def test_admin_can_list_view_and_delete_album_images(settings, tmp_path, monkeypatch):
    settings.MEDIA_ROOT = tmp_path
    settings.USE_IMGBB_STORAGE = False
    settings.USE_S3_STORAGE = False
    settings.CELERY_TASK_ALWAYS_EAGER = True

    event = Event.objects.create(
        slug="admin-manage-album",
        code="SUH-ADM1",
        name_en="Admin Manage Album",
        name_ar="إدارة الألبوم",
    )
    other_event = Event.objects.create(
        slug="other-album",
        code="SUH-ADM2",
        name_en="Other Album",
        name_ar="ألبوم آخر",
    )

    admin = get_user_model().objects.create_superuser(
        username="khan_admin",
        email="khan_admin@example.com",
        password="StrongAdminPassword!99",
    )
    cameraman = get_user_model().objects.create_user(
        username="cam_non_admin",
        email="cam_non_admin@example.com",
        password="StrongPassword!99",
    )

    client = APIClient()
    client.force_authenticate(user=cameraman)

    # Upload a photo as cameraman
    img_1 = _make_jpeg_bytes(color=(15, 25, 35))
    img_2 = _make_jpeg_bytes(color=(80, 90, 100))
    upload_resp = client.post(
        f"/api/v1/studio/events/{event.slug}/photos/upload/",
        data={
            "files": [
                SimpleUploadedFile("img1.jpg", img_1, content_type="image/jpeg"),
                SimpleUploadedFile("img2.jpg", img_2, content_type="image/jpeg"),
            ]
        },
        format="multipart",
    )
    assert upload_resp.status_code == 201
    photos = list(EventPhoto.objects.filter(event=event).order_by("sort_order", "created_at"))
    assert len(photos) == 2
    photo_1, photo_2 = photos
    photo_2.face_index_status = EventPhoto.ProcessingStatus.FAILED
    photo_2.processing_error = "sample error"
    photo_2.save(update_fields=["face_index_status", "processing_error"])

    list_url = f"/api/v1/public/albums/{event.slug}/photos/"
    detail_url = f"/api/v1/public/albums/{event.slug}/photos/{photo_1.id}/"

    # Unauthenticated -> 401
    anon_client = APIClient()
    assert anon_client.get(list_url).status_code == 401
    assert anon_client.get(detail_url).status_code == 401
    assert anon_client.delete(detail_url).status_code == 401

    # Non-admin cameraman -> 403
    assert client.get(list_url).status_code == 403
    assert client.get(detail_url).status_code == 403
    assert client.delete(detail_url).status_code == 403

    # Admin can list all photos in album
    client.force_authenticate(user=admin)
    list_resp = client.get(list_url)
    assert list_resp.status_code == 200
    assert list_resp.data["count"] == 2
    assert "original_url" in list_resp.data["results"][0]
    assert "preview_url" in list_resp.data["results"][0]
    assert "thumbnail_url" in list_resp.data["results"][0]

    # Admin can filter by processing status
    failed_resp = client.get(list_url, {"status": "failed"})
    assert failed_resp.status_code == 200
    assert failed_resp.data["count"] == 1
    assert failed_resp.data["results"][0]["id"] == str(photo_2.id)
    assert failed_resp.data["results"][0]["processing_error"] == "sample error"

    # Admin can view single photo detail
    detail_resp = client.get(detail_url)
    assert detail_resp.status_code == 200
    assert detail_resp.data["id"] == str(photo_1.id)
    assert detail_resp.data["original_filename"] == "img1.jpg"
    assert detail_resp.data["original_url"].endswith(photo_1.original_key)

    # Cross-album access returns 404
    wrong_album_url = f"/api/v1/public/albums/{other_event.slug}/photos/{photo_1.id}/"
    assert client.get(wrong_album_url).status_code == 404
    assert client.delete(wrong_album_url).status_code == 404

    # Local files exist before delete
    orig_path = tmp_path / photo_1.original_key
    prev_path = tmp_path / photo_1.preview_key
    thumb_path = tmp_path / photo_1.thumbnail_key
    assert orig_path.exists()
    assert prev_path.exists()
    assert thumb_path.exists()

    # Admin deletes photo_1 -> DB row & local files removed
    del_resp = client.delete(detail_url)
    assert del_resp.status_code == 204
    assert not EventPhoto.objects.filter(id=photo_1.id).exists()
    assert not orig_path.exists()
    assert not prev_path.exists()
    assert not thumb_path.exists()

    # Photo_2 remains untouched
    assert EventPhoto.objects.filter(id=photo_2.id).exists()

    # S3 delete + multipart abort path
    settings.USE_S3_STORAGE = True
    settings.AWS_STORAGE_BUCKET_NAME = "test-bucket"
    deleted_keys = []
    aborted_uploads = []

    class FakeS3:
        def delete_object(self, Bucket, Key):
            deleted_keys.append((Bucket, Key))

        def abort_multipart_upload(self, Bucket, Key, UploadId):
            aborted_uploads.append((Bucket, Key, UploadId))

    monkeypatch.setattr("apps.galleries.storage.get_s3_client", lambda: FakeS3())
    monkeypatch.setattr("apps.galleries.services.multipart.get_s3_client", lambda: FakeS3())

    photo_2.multipart_upload_id = "mp-abort-1"
    photo_2.original_key = f"events/{event.slug}/originals/{photo_2.id}.jpg"
    photo_2.preview_key = f"events/{event.slug}/previews/{photo_2.id}.webp"
    photo_2.thumbnail_key = "https://i.ibb.co/remote/thumb.webp"  # remote URL should be skipped
    photo_2.save()

    s3_del_resp = client.delete(f"/api/v1/public/albums/{event.slug}/photos/{photo_2.id}/")
    assert s3_del_resp.status_code == 204
    assert not EventPhoto.objects.filter(id=photo_2.id).exists()
    assert aborted_uploads == [("test-bucket", photo_2.original_key, "mp-abort-1")]
    assert deleted_keys == [
        ("test-bucket", photo_2.original_key),
        ("test-bucket", photo_2.preview_key),
    ]


@pytest.mark.django_db
def test_admin_album_photo_endpoints_in_openapi_schema():
    client = APIClient()
    resp = client.get("/api/schema/", {"format": "json"})
    assert resp.status_code == 200
    schema = resp.json()

    list_op = schema["paths"]["/api/v1/public/albums/{slug}/photos/"]["get"]
    assert list_op["tags"] == ["v1"]
    param_names = {p["name"] for p in list_op.get("parameters", [])}
    assert "status" in param_names

    detail_path = schema["paths"]["/api/v1/public/albums/{slug}/photos/{photo_id}/"]
    assert "get" in detail_path
    assert "delete" in detail_path


@pytest.mark.django_db
def test_studio_event_photo_list_for_cameraman():
    event = Event.objects.create(
        slug="draft-album",
        code="SUH-DR1",
        name_en="Draft Album",
        name_ar="مسودة",
        is_published=False,
    )
    photo_indexed = EventPhoto.objects.create(
        event=event,
        original_filename="p1.jpg",
        original_key=f"events/{event.slug}/originals/p1.jpg",
        face_index_status=EventPhoto.ProcessingStatus.INDEXED,
        sort_order=1,
    )
    EventPhoto.objects.create(
        event=event,
        original_filename="p2.jpg",
        original_key=f"events/{event.slug}/originals/p2.jpg",
        face_index_status=EventPhoto.ProcessingStatus.PENDING,
        sort_order=2,
    )

    client = APIClient()
    # Unauthenticated requests are rejected
    assert client.get(f"/api/v1/studio/events/{event.slug}/photos/").status_code == 401

    # Non-staff cameraman can list photos (including unpublished albums)
    cameraman = get_user_model().objects.create_user(
        username="cam_viewer",
        password="secret",
        is_staff=False,
    )
    client.force_authenticate(user=cameraman)

    all_resp = client.get(f"/api/v1/studio/events/{event.slug}/photos/")
    assert all_resp.status_code == 200
    assert all_resp.data["count"] == 2
    assert [p["original_filename"] for p in all_resp.data["results"]] == ["p1.jpg", "p2.jpg"]
    assert "original_url" not in all_resp.data["results"][0]

    # Optional ?status= filter works
    filtered_resp = client.get(f"/api/v1/studio/events/{event.slug}/photos/", {"status": "indexed"})
    assert filtered_resp.status_code == 200
    assert filtered_resp.data["count"] == 1
    assert filtered_resp.data["results"][0]["id"] == str(photo_indexed.id)

    # Unknown album returns 404
    assert client.get("/api/v1/studio/events/does-not-exist/photos/").status_code == 404

    # OpenAPI schema includes the endpoint and status query parameter
    schema_resp = client.get("/api/schema/", {"format": "json"})
    assert schema_resp.status_code == 200
    op = schema_resp.json()["paths"]["/api/v1/studio/events/{slug}/photos/"]["get"]
    assert "status" in {p["name"] for p in op.get("parameters", [])}
