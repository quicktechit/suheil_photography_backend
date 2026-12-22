from celery import shared_task
from django.conf import settings
from django.core.mail import send_mail
from apps.bookings.models import BookingInquiry


@shared_task(queue="notifications")
def notify_studio_new_booking(inquiry_id: str) -> None:
    inquiry = BookingInquiry.objects.get(id=inquiry_id)
    subject = f"New Booking Inquiry — {inquiry.customer_name} ({inquiry.event_date})"
    body = (
        f"Customer: {inquiry.customer_name}\n"
        f"WhatsApp: {inquiry.phone_whatsapp}\n"
        f"Event Date: {inquiry.event_date}\n"
        f"Package: {inquiry.package_name_snapshot or 'Custom'}\n"
        f"Language: {inquiry.preferred_language}\n"
        f"Notes: {inquiry.notes or 'None'}\n"
    )
    send_mail(
        subject=subject,
        message=body,
        from_email=settings.STUDIO_COORDINATOR_EMAIL,
        recipient_list=[settings.STUDIO_COORDINATOR_EMAIL],
        fail_silently=True,
    )
