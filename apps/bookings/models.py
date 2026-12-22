"""Wedding packages and booking inquiry models."""
import uuid
from django.db import models


class Package(models.Model):
    slug = models.SlugField(max_length=80, unique=True)
    name_en = models.CharField(max_length=120)
    name_ar = models.CharField(max_length=120)
    tag_en = models.CharField(max_length=80, blank=True)
    tag_ar = models.CharField(max_length=80, blank=True)
    price_qar = models.PositiveIntegerField()
    is_featured = models.BooleanField(default=False)
    items_en = models.JSONField(default=list)
    items_ar = models.JSONField(default=list)
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "price_qar"]

    def __str__(self) -> str:
        return f"{self.name_en} ({self.price_qar} QAR)"


class BookingInquiry(models.Model):
    class Status(models.TextChoices):
        NEW = "new", "New"
        CONTACTED = "contacted", "Contacted"
        CONFIRMED = "confirmed", "Confirmed"
        ARCHIVED = "archived", "Archived"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer_name = models.CharField(max_length=160)
    phone_whatsapp = models.CharField(max_length=32)
    event_date = models.DateField()
    package = models.ForeignKey(Package, on_delete=models.SET_NULL, null=True, blank=True, related_name="inquiries")
    package_name_snapshot = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    preferred_language = models.CharField(max_length=4, choices=[("en", "English"), ("ar", "Arabic")], default="en")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if self.package and not self.package_name_snapshot:
            self.package_name_snapshot = self.package.name_en
        super().save(*args, **kwargs)
