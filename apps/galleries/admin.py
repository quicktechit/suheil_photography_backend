"""Customized Django Admin with inline previews, bulk re-queue actions, and upload batch tracking."""
from django.contrib import admin, messages
from django.db.models import Count, Q
from django.utils.html import format_html
from apps.galleries.models import Event, EventPhoto, UploadBatch
from apps.galleries.tasks import generate_photo_derivatives


class EventPhotoInline(admin.TabularInline):
    model = EventPhoto
    extra = 0
    fields = ("thumbnail_preview", "original_filename", "file_size_mb", "face_index_status", "faces_detected", "is_cover", "sort_order")
    readonly_fields = ("thumbnail_preview", "file_size_mb", "face_index_status", "faces_detected")
    ordering = ("sort_order", "created_at")

    @admin.display(description="Preview")
    def thumbnail_preview(self, obj: EventPhoto):
        if obj.thumbnail_key:
            src = (
                obj.thumbnail_key
                if obj.thumbnail_key.startswith(("http://", "https://"))
                else f"/media/{obj.thumbnail_key}"
            )
            return format_html(
                '<img src="{}" style="height:44px;width:44px;object-fit:cover;border-radius:4px;" />',
                src,
            )
        return "Processing"

    @admin.display(description="Size")
    def file_size_mb(self, obj: EventPhoto):
        return f"{obj.file_size_bytes / (1024 * 1024):.1f} MB"


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ("code", "name_en", "photo_totals", "indexed_totals", "watermark_enabled", "is_published", "event_date")
    list_filter = ("is_published", "watermark_enabled", "event_date")
    search_fields = ("code", "slug", "name_en", "name_ar", "venue_en")
    prepopulated_fields = {"slug": ("name_en",)}
    inlines = [EventPhotoInline]
    actions = ["publish_events", "unpublish_events", "requeue_failed_photos"]

    fieldsets = (
        ("Identity", {"fields": ("code", "slug", "event_date", "is_published")}),
        ("English Metadata", {"fields": ("name_en", "date_label_en", "venue_en", "tag_en", "description_en")}),
        ("Arabic Metadata (العربية)", {"fields": ("name_ar", "date_label_ar", "venue_ar", "tag_ar", "description_ar")}),
        ("Processing", {"fields": ("watermark_enabled",)}),
    )

    def save_model(self, request, obj, form, change):
        obj.access_mode = Event.AccessMode.PUBLIC
        obj.access_pin_hash = ""
        super().save_model(request, obj, form, change)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _total=Count("photos"),
            _indexed=Count("photos", filter=Q(photos__face_index_status="indexed")),
        )

    @admin.display(description="Photos", ordering="_total")
    def photo_totals(self, obj):
        return obj._total

    @admin.display(description="Indexed", ordering="_indexed")
    def indexed_totals(self, obj):
        return f"{obj._indexed} / {obj._total}"

    @admin.action(description="Publish selected events")
    def publish_events(self, request, queryset):
        updated = queryset.update(is_published=True)
        self.message_user(request, f"Published {updated} event(s).", messages.SUCCESS)

    @admin.action(description="Unpublish selected events")
    def unpublish_events(self, request, queryset):
        updated = queryset.update(is_published=False)
        self.message_user(request, f"Unpublished {updated} event(s).", messages.SUCCESS)

    @admin.action(description="Re-queue failed photos for async processing")
    def requeue_failed_photos(self, request, queryset):
        failed = EventPhoto.objects.filter(event__in=queryset, face_index_status="failed")
        count = 0
        for photo in failed.iterator():
            generate_photo_derivatives.delay(str(photo.id))
            count += 1
        self.message_user(request, f"Re-queued {count} failed photo(s).", messages.INFO)


@admin.register(EventPhoto)
class EventPhotoAdmin(admin.ModelAdmin):
    list_display = ("original_filename", "event", "size_mb", "dimensions", "face_index_status", "faces_detected", "is_cover", "created_at")
    list_filter = ("face_index_status", "content_type", "event")
    search_fields = ("original_filename", "sha256_checksum", "event__code")
    readonly_fields = ("original_key", "preview_key", "thumbnail_key", "sha256_checksum", "width", "height", "faces_detected", "processing_error", "processed_at")
    actions = ["reprocess_selected_photos"]

    @admin.display(description="Size")
    def size_mb(self, obj):
        return f"{obj.file_size_bytes / (1024 * 1024):.1f} MB"

    @admin.display(description="Resolution")
    def dimensions(self, obj):
        return f"{obj.width}×{obj.height}" if obj.width and obj.height else "—"

    @admin.action(description="Regenerate WebP previews & re-index faces")
    def reprocess_selected_photos(self, request, queryset):
        for photo in queryset.iterator():
            generate_photo_derivatives.delay(str(photo.id))
        self.message_user(request, f"Enqueued {queryset.count()} photo(s) onto media_fast queue.", messages.SUCCESS)


@admin.register(UploadBatch)
class UploadBatchAdmin(admin.ModelAdmin):
    list_display = ("id", "event", "source_device", "confirmed_files", "total_files", "failed_files", "size_gb", "status", "created_at")
    list_filter = ("status", "event")
    readonly_fields = ("id", "idempotency_key", "created_at", "updated_at")

    @admin.display(description="Total Size")
    def size_gb(self, obj):
        return f"{obj.total_bytes / (1024 ** 3):.2f} GB"
