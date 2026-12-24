"""Pytest verification for cameraman register, login (username/email), default admin, and profile APIs."""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

User = get_user_model()


@pytest.mark.django_db
def test_cameraman_register_login_and_profile_flow():
    client = APIClient()

    # Cannot register with reserved default admin username or request admin privileges
    reserved_resp = client.post(
        "/api/v1/studio/auth/register/",
        data={
            "username": "Khan",
            "email": "fake-admin@example.com",
            "password": "StrongPassword!99",
        },
        format="json",
    )
    assert reserved_resp.status_code == 400
    assert "username" in reserved_resp.data

    for field in ("is_staff", "is_superuser", "is_admin"):
        priv_resp = client.post(
            "/api/v1/studio/auth/register/",
            data={
                "username": f"cam_{field}",
                "email": f"{field}@example.com",
                "password": "StrongPassword!99",
                field: True,
            },
            format="json",
        )
        assert priv_resp.status_code == 403
        assert priv_resp.data["code"] == "admin_creation_forbidden"

    # Register a new cameraman (always non-admin)
    reg_resp = client.post(
        "/api/v1/studio/auth/register/",
        data={
            "username": "ali_cam",
            "email": "Ali.Cam@Example.com",
            "password": "StrongPassword!99",
            "first_name": "Ali",
            "last_name": "Hassan",
        },
        format="json",
    )
    assert reg_resp.status_code == 201
    assert "access" in reg_resp.data
    assert "refresh" in reg_resp.data
    assert reg_resp.data["user"]["username"] == "ali_cam"
    assert reg_resp.data["user"]["email"] == "ali.cam@example.com"
    assert reg_resp.data["user"]["full_name"] == "Ali Hassan"
    assert reg_resp.data["user"]["is_staff"] is False
    created_user = User.objects.get(username="ali_cam")
    assert created_user.is_staff is False
    assert created_user.is_superuser is False

    # Duplicate username or email is rejected
    dup_resp = client.post(
        "/api/v1/studio/auth/register/",
        data={
            "username": "ALI_CAM",
            "email": "ali.cam@example.com",
            "password": "StrongPassword!99",
        },
        format="json",
    )
    assert dup_resp.status_code == 400
    assert "username" in dup_resp.data
    assert "email" in dup_resp.data

    # Login with username
    login_resp = client.post(
        "/api/v1/studio/auth/login/",
        data={"username": "ali_cam", "password": "StrongPassword!99"},
        format="json",
    )
    assert login_resp.status_code == 200
    assert "access" in login_resp.data
    assert login_resp.data["user"]["username"] == "ali_cam"

    # Login with email
    email_login_resp = client.post(
        "/api/v1/studio/auth/login/",
        data={"username": "ALI.CAM@example.com", "password": "StrongPassword!99"},
        format="json",
    )
    assert email_login_resp.status_code == 200
    token = email_login_resp.data["access"]

    # Wrong password rejected
    bad_login = client.post(
        "/api/v1/studio/auth/login/",
        data={"username": "ali_cam", "password": "wrong-password"},
        format="json",
    )
    assert bad_login.status_code == 401

    # Profile requires authentication
    unauth_profile = client.get("/api/v1/studio/auth/profile/")
    assert unauth_profile.status_code == 401

    # Authenticated GET profile
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    profile_resp = client.get("/api/v1/studio/auth/profile/")
    assert profile_resp.status_code == 200
    assert profile_resp.data["username"] == "ali_cam"
    assert profile_resp.data["email"] == "ali.cam@example.com"

    # Authenticated PATCH profile (cannot escalate is_staff)
    patch_resp = client.patch(
        "/api/v1/studio/auth/profile/",
        data={"first_name": "Mohammed", "is_staff": True},
        format="json",
    )
    assert patch_resp.status_code == 200
    assert patch_resp.data["first_name"] == "Mohammed"
    assert patch_resp.data["is_staff"] is False


@pytest.mark.django_db
def test_default_admin_can_login():
    admin = User.objects.create_superuser(
        username="khan",
        email="khan@gmail.com",
        password="StrongAdminPassword!99",
    )
    assert admin.is_staff is True
    assert admin.is_superuser is True
    assert admin.is_active is True

    client = APIClient()
    login_resp = client.post(
        "/api/v1/studio/auth/login/",
        data={"username": "khan", "password": "StrongAdminPassword!99"},
        format="json",
    )
    assert login_resp.status_code == 200
    assert login_resp.data["user"]["username"] == "khan"
    assert login_resp.data["user"]["is_staff"] is True


@pytest.mark.django_db
def test_cameraman_auth_endpoints_in_openapi_schema():
    client = APIClient()
    resp = client.get("/api/schema/", {"format": "json"})
    assert resp.status_code == 200
    schema = resp.json()

    for path in (
        "/api/v1/studio/auth/register/",
        "/api/v1/studio/auth/login/",
    ):
        op = schema["paths"][path]["post"]
        assert op["tags"] == ["v1"]
        assert "requestBody" in op

    profile_paths = schema["paths"]["/api/v1/studio/auth/profile/"]
    assert "get" in profile_paths
    assert "patch" in profile_paths
    assert "requestBody" in profile_paths["patch"]
