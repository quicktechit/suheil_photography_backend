from django.urls import path
from apps.studio.auth_views import (
    CameramanLoginView,
    CameramanProfileView,
    CameramanRegisterView,
)
from apps.studio.views import (
    BulkConfirmPhotosView,
    BulkPresignPhotosView,
    EventIndexStatusView,
    StudioBatchListView,
    StudioBookingDetailView,
    StudioBookingListUpdateView,
    StudioDirectUploadPhotosView,
    StudioEventDetailView,
    StudioEventListCreateView,
    StudioEventPhotoListView,
    StudioPackageDetailView,
    StudioPackageListCreateView,
)

urlpatterns = [
    path("auth/register/", CameramanRegisterView.as_view(), name="cameraman-register"),
    path("auth/login/", CameramanLoginView.as_view(), name="cameraman-login"),
    path("auth/profile/", CameramanProfileView.as_view(), name="cameraman-profile"),
    path("events/", StudioEventListCreateView.as_view(), name="studio-events"),
    path("events/<slug:slug>/", StudioEventDetailView.as_view(), name="studio-event-detail"),
    path("events/<slug:slug>/photos/", StudioEventPhotoListView.as_view(), name="studio-event-photos"),
    path("events/<slug:slug>/photos/upload/", StudioDirectUploadPhotosView.as_view(), name="studio-direct-upload"),
    path("events/<slug:slug>/photos/presign/", BulkPresignPhotosView.as_view(), name="studio-bulk-presign"),
    path("events/<slug:slug>/photos/confirm/", BulkConfirmPhotosView.as_view(), name="studio-bulk-confirm"),
    path("events/<slug:slug>/index-status/", EventIndexStatusView.as_view(), name="studio-index-status"),
    path("packages/", StudioPackageListCreateView.as_view(), name="studio-packages"),
    path("packages/<int:pk>/", StudioPackageDetailView.as_view(), name="studio-package-detail"),
    path("batches/", StudioBatchListView.as_view(), name="studio-batches"),
    path("bookings/", StudioBookingListUpdateView.as_view(), name="studio-bookings"),
    path("bookings/<uuid:pk>/", StudioBookingDetailView.as_view(), name="studio-booking-detail"),
]
