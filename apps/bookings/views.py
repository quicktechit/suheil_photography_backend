from rest_framework import generics, permissions
from rest_framework.throttling import ScopedRateThrottle
from apps.bookings.models import Package
from apps.bookings.serializers import BookingInquirySerializer, PackageSerializer
from apps.bookings.tasks import notify_studio_new_booking


class PackageListView(generics.ListAPIView):
    permission_classes = [permissions.AllowAny]
    serializer_class = PackageSerializer
    queryset = Package.objects.filter(is_active=True)


class BookingCreateView(generics.CreateAPIView):
    permission_classes = [permissions.AllowAny]
    serializer_class = BookingInquirySerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "bookings"

    def perform_create(self, serializer):
        inquiry = serializer.save()
        notify_studio_new_booking.delay(str(inquiry.id))
