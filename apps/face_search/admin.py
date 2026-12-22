from django.contrib import admin
from apps.face_search.models import FaceSearchSession, PhotoFaceEmbedding


@admin.register(FaceSearchSession)
class FaceSearchSessionAdmin(admin.ModelAdmin):
    list_display = ("created_at", "event", "status", "matches_count", "latency_ms")
    list_filter = ("status", "event")
    readonly_fields = ("id", "event", "matches_count", "status", "latency_ms", "created_at")


@admin.register(PhotoFaceEmbedding)
class PhotoFaceEmbeddingAdmin(admin.ModelAdmin):
    list_display = ("photo", "event", "confidence", "created_at")
    list_filter = ("event",)
    readonly_fields = ("photo", "event", "bbox", "confidence", "created_at")
