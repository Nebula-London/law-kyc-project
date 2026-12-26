from django.conf import settings
from django.db import models

from core.crypto import EncryptedJSONField, EncryptedTextField
from core.models import UUIDModel


class OutboundEmail(UUIDModel):
    """Outbox and permanent record of what was sent to whom."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"

    kind = models.CharField(max_length=40)
    to = models.EmailField()
    subject = models.CharField(max_length=250)
    context = EncryptedJSONField(null=True, blank=True)
    body = EncryptedTextField(blank=True)
    is_secret = models.BooleanField(default=False)
    matter = models.ForeignKey(
        "clients.Matter", null=True, blank=True, on_delete=models.PROTECT, related_name="emails"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reply_to = models.EmailField(blank=True)
    message_id = models.CharField(max_length=200, blank=True, db_index=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
