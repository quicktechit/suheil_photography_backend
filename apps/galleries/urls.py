from django.urls import path
from apps.galleries.public_upload_views import (
    PublicAlbumGetOrCreateView,
    PublicAlbumListView,
    PublicAlbumPhotoDetailView,
    PublicAlbumPhotoListView,
    PublicAlbumStatusView,
    PublicBulkConfirmPhotosView,
    PublicBulkPresignPhotosView,
)
from apps.galleries.views import (
    EventDetailView,
    EventListView,
    PhotoDownloadView,
    VerifyEventPinView,
)

urlpatterns = [
    # Public Gallery Reading
    path("events/", EventListView.as_view(), name="event-list"),
    path("events/<slug:slug>/", EventDetailView.as_view(), name="event-detail"),
    path("events/<slug:slug>/verify-pin/", VerifyEventPinView.as_view(), name="event-verify-pin"),
    path("events/<slug:slug>/photos/<uuid:photo_id>/download/", PhotoDownloadView.as_view(), name="photo-download"),
    # Public User Bulk Upload (NO AUTH REQUIRED — select or create album, then bulk upload)
    path("public/albums/", PublicAlbumListView.as_view(), name="public-album-list"),
    path("public/albums/get-or-create/", PublicAlbumGetOrCreateView.as_view(), name="public-album-get-or-create"),
    path("public/albums/<slug:slug>/photos/", PublicAlbumPhotoListView.as_view(), name="public-album-photos"),
    path("public/albums/<slug:slug>/photos/presign/", PublicBulkPresignPhotosView.as_view(), name="public-bulk-presign"),
    path("public/albums/<slug:slug>/photos/confirm/", PublicBulkConfirmPhotosView.as_view(), name="public-bulk-confirm"),
    path("public/albums/<slug:slug>/photos/<uuid:photo_id>/", PublicAlbumPhotoDetailView.as_view(), name="public-album-photo-detail"),
    path("public/albums/<slug:slug>/status/", PublicAlbumStatusView.as_view(), name="public-album-status"),
]
