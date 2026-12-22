from django.contrib import admin
from apps.bookings.models import BookingInquiry, Package


@admin.register(Package)
class PackageAdmin(admin.ModelAdmin):
    list_display = ("name_en", "price_qar", "is_featured", "sort_order", "is_active")
    list_editable = ("price_qar", "is_featured", "sort_order", "is_active")


@admin.register(BookingInquiry)
class BookingInquiryAdmin(admin.ModelAdmin):
    list_display = ("customer_name", "phone_whatsapp", "event_date", "package_name_snapshot", "status", "created_at")
    list_filter = ("status", "preferred_language", "event_date")
    search_fields = ("customer_name", "phone_whatsapp", "notes")
    list_editable = ("status",)
