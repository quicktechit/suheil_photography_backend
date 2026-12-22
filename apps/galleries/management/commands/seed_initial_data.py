"""Management command to seed default admin, Suhail Photography events, and wedding packages."""
import os
from datetime import date
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from apps.bookings.models import Package
from apps.galleries.models import Event


class Command(BaseCommand):
    help = "Seed default admin account, initial bilingual wedding packages, and sample events."

    def handle(self, *args, **options):
        # Ensure default admin account exists
        User = get_user_model()
        admin_username = os.environ.get("DEFAULT_ADMIN_USERNAME", "khan")
        admin_email = os.environ.get("DEFAULT_ADMIN_EMAIL", "khan@gmail.com")
        admin_password = os.environ.get("DEFAULT_ADMIN_PASSWORD", "112233")

        admin_user, created = User.objects.get_or_create(
            username=admin_username,
            defaults={
                "email": admin_email,
                "is_staff": True,
                "is_superuser": True,
                "is_active": True,
            },
        )
        if created:
            admin_user.set_password(admin_password)
            admin_user.save()
            self.stdout.write(self.style.SUCCESS(f"Created default admin account '{admin_username}'."))
        else:
            changed = False
            if not admin_user.is_staff or not admin_user.is_superuser or not admin_user.is_active:
                admin_user.is_staff = True
                admin_user.is_superuser = True
                admin_user.is_active = True
                changed = True
            if not admin_user.has_usable_password():
                admin_user.set_password(admin_password)
                changed = True
            if changed:
                admin_user.save()

        packages = [
            {
                "slug": "essential",
                "name_en": "Essential",
                "name_ar": "الباقة الأساسية",
                "tag_en": "Intimate Events",
                "tag_ar": "للمناسبات الخاصة",
                "price_qar": 2500,
                "is_featured": False,
                "sort_order": 1,
                "items_en": [
                    "4 hours of full-resolution photography",
                    "Online private gallery with face search",
                    "250 professionally color-graded photos",
                ],
                "items_ar": [
                    "٤ ساعات تصوير عالي الدقة",
                    "معرض خاص مع البحث بالوجه",
                    "٢٥٠ صورة معدّلة باحترافية",
                ],
            },
            {
                "slug": "signature",
                "name_en": "Signature",
                "name_ar": "الباقة المميزة",
                "tag_en": "Most Popular",
                "tag_ar": "الأكثر طلباً",
                "price_qar": 4500,
                "is_featured": True,
                "sort_order": 2,
                "items_en": [
                    "8 hours coverage with 2 photographers",
                    "Instant mobile bulk upload during event",
                    "AI face search gallery & PIN protection",
                    "600+ edited high-resolution photos",
                ],
                "items_ar": [
                    "٨ ساعات تغطية مع مصورَين",
                    "رفع فوري للصور من الجوال أثناء الحفل",
                    "معرض بحث بالوجه وحماية برمز سري",
                    "أكثر من ٦٠٠ صورة عالية الدقة",
                ],
            },
            {
                "slug": "full-wedding",
                "name_en": "Full Wedding",
                "name_ar": "باقة الزفاف الكاملة",
                "tag_en": "Royal Coverage",
                "tag_ar": "تغطية ملكية شاملة",
                "price_qar": 7500,
                "is_featured": False,
                "sort_order": 3,
                "items_en": [
                    "Full-day coverage (3 photographers)",
                    "Same-evening live guest face-search gallery",
                    "1,200+ full-res photos + archival cloud backup",
                    "Luxury printed Doha studio album",
                ],
                "items_ar": [
                    "تغطية اليوم الكامل (٣ مصورين)",
                    "معرض بحث بالوجه متاح للضيوف نفس المساء",
                    "أكثر من ١٢٠٠ صورة مع نسخ احتياطي سحابي",
                    "ألبوم مطبوع فاخر من استوديو الدوحة",
                ],
            },
        ]
        for pkg in packages:
            Package.objects.update_or_create(slug=pkg["slug"], defaults=pkg)

        events = [
            ("event-01", "SUH-EV-01", "Al-Thani Majlis Reception", "استقبال مجلس آل ثاني", date(2026, 11, 14), "Doha, Qatar", "public"),
            ("event-02", "SUH-EV-02", "Pearl Doha Wedding", "حفل زفاف اللؤلؤة الدوحة", date(2026, 12, 2), "The Pearl-Qatar", "pin_protected"),
            ("event-03", "SUH-EV-03", "Katara Evening Gala", "حفل كتارا المسائي", date(2026, 12, 10), "Katara Cultural Village", "face_only"),
        ]
        for slug, code, en, ar, ev_date, venue, mode in events:
            Event.objects.get_or_create(
                slug=slug,
                defaults={
                    "code": code,
                    "name_en": en,
                    "name_ar": ar,
                    "event_date": ev_date,
                    "venue_en": venue,
                    "venue_ar": "قطر",
                    "access_mode": mode,
                },
            )
        self.stdout.write(self.style.SUCCESS("Seeded default admin, packages, and initial events."))
