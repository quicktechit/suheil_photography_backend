from django.urls import path
from apps.bookings.views import BookingCreateView, PackageListView

urlpatterns = [
    path("packages/", PackageListView.as_view(), name="package-list"),
    path("bookings/", BookingCreateView.as_view(), name="booking-create"),
]
