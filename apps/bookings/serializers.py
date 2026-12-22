from rest_framework import serializers
from apps.bookings.models import BookingInquiry, Package


class PackageSerializer(serializers.ModelSerializer):
    class Meta:
        model = Package
        fields = [
            "id",
            "slug",
            "name_en",
            "name_ar",
            "tag_en",
            "tag_ar",
            "price_qar",
            "is_featured",
            "items_en",
            "items_ar",
            "sort_order",
        ]


class BookingInquirySerializer(serializers.ModelSerializer):
    class Meta:
        model = BookingInquiry
        fields = [
            "id",
            "customer_name",
            "phone_whatsapp",
            "event_date",
            "package",
            "package_name_snapshot",
            "notes",
            "preferred_language",
            "status",
            "created_at",
        ]
        read_only_fields = ["id", "package_name_snapshot", "status", "created_at"]
