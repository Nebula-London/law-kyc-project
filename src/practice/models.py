"""Modules 3 to 5: letters, deadlines and file reviews, communications, time.

The specification covers these in outline only. This is a working first version
to react to, switched on or off with OPTIONAL_MODULES.
"""
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from core.crypto import EncryptedTextField
from core.models import UUIDModel

UNIT_MINUTES = 6

User = settings.AUTH_USER_MODEL


# --- Module 3 -----------------------------------------------------------------

class LetterTemplate(models.Model):
    name = models.CharField(max_length=120, unique=True)
    body = models.TextField(
        help_text="Tokens: {{client_name}}, {{first_name}}, {{case_reference}}, {{matter_title}}, {{responsible}}, "
                  "{{firm_name}}, {{firm_phone}}, {{today}}. Start a line with # for a heading or - for a bullet."
    )
    needs_acceptance = models.BooleanField("Client must accept it in the portal", default=True)
    send_with_invitation = models.BooleanField(
        "Send automatically with the first invitation", default=False,
        help_text="Leave off until the wording has been approved.",
    )
    is_archived = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Letter(UUIDModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SENT = "sent", "Sent"
        ACCEPTED = "accepted", "Accepted by client"

    matter = models.ForeignKey("clients.Matter", on_delete=models.PROTECT, related_name="letters")
    title = models.CharField(max_length=120)
    body = EncryptedTextField()
    needs_acceptance = models.BooleanField(default=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    file = models.OneToOneField("documents.StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="letter")
    created_by = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_name = models.CharField(max_length=200, blank=True)
    accepted_ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class MatterOpening(UUIDModel):
    """The internal Matter Open Form, filled from the questionnaire. The checks
    below are the parts only a person can do."""

    class Risk(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    matter = models.OneToOneField("clients.Matter", on_delete=models.PROTECT, related_name="opening")
    created_at = models.DateTimeField(auto_now_add=True)
    conflict_checked = models.BooleanField("Conflict of interest search done", default=False)
    identity_verified = models.BooleanField("Identity and address verified", default=False)
    funds_checked = models.BooleanField("Source of funds checked", default=False)
    sanctions_checked = models.BooleanField("Sanctions list checked", default=False)
    risk = models.CharField("Risk rating", max_length=10, choices=Risk.choices, blank=True)
    fee_basis = models.CharField("Fee arrangement", max_length=200, blank=True)
    notes = EncryptedTextField(blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    file = models.OneToOneField("documents.StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="opening")


class Deadline(UUIDModel):
    class Kind(models.TextChoices):
        SUBMISSION = "submission", "Home Office submission window"
        VISA_EXPIRY = "visa_expiry", "Visa expiry"
        APPEAL = "appeal", "Appeal deadline"
        OTHER = "other", "Other deadline"

    matter = models.ForeignKey("clients.Matter", on_delete=models.PROTECT, related_name="deadlines")
    kind = models.CharField(max_length=15, choices=Kind.choices)
    description = models.CharField(max_length=200, blank=True)
    date = models.DateField()
    tell_client_email = models.BooleanField("Email the client", default=True)
    tell_client_post = models.BooleanField("Also write by post", default=False)
    done_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["date"]

    @property
    def label(self):
        return self.description or self.get_kind_display()

    @property
    def days_left(self):
        return (self.date - timezone.localdate()).days


class DeadlineAlert(models.Model):
    """One row per alert, so a repeated task can never alert twice."""

    deadline = models.ForeignKey(Deadline, on_delete=models.CASCADE, related_name="alerts")
    days_before = models.SmallIntegerField()
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["deadline", "days_before"], name="one_alert_per_step")]


class PostItem(UUIDModel):
    """A letter to print and put in the post. Someone ticks it off when it has gone."""

    matter = models.ForeignKey("clients.Matter", on_delete=models.PROTECT, related_name="post_items")
    title = models.CharField(max_length=200)
    address = EncryptedTextField(blank=True)
    file = models.OneToOneField("documents.StoredFile", on_delete=models.PROTECT, related_name="post_item")
    created_at = models.DateTimeField(auto_now_add=True)
    posted_at = models.DateTimeField(null=True, blank=True)
    posted_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["created_at"]


class FileReview(UUIDModel):
    CHECKS = (
        ("instructions", "Instructions and advice are recorded in writing"),
        ("client_care", "Client care letter and terms are on file"),
        ("key_dates", "Key dates are recorded and correct"),
        ("progress", "The matter is progressing without avoidable delay"),
        ("costs", "Costs information given to the client is up to date"),
        ("risk", "Risk rating is still right"),
    )

    matter = models.ForeignKey("clients.Matter", on_delete=models.PROTECT, related_name="file_reviews")
    due_on = models.DateField()
    checks = models.JSONField(default=list, blank=True)
    actions = models.TextField("Actions needed", blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["due_on"]
        constraints = [
            models.UniqueConstraint(fields=["matter"], condition=models.Q(completed_at=None), name="one_open_review_per_matter")
        ]

    @property
    def is_overdue(self):
        return self.completed_at is None and self.due_on < timezone.localdate()


# --- Module 4 -----------------------------------------------------------------

class Communication(UUIDModel):
    class Kind(models.TextChoices):
        EMAIL_IN = "email_in", "Email received"
        TELEPHONE = "telephone", "Telephone call"
        CONFERENCE = "conference", "Conference or meeting"
        HOME_OFFICE = "home_office", "Home Office discussion"
        NOTE = "note", "File note"

    matter = models.ForeignKey(
        "clients.Matter", null=True, blank=True, on_delete=models.PROTECT, related_name="communications"
    )
    kind = models.CharField(max_length=12, choices=Kind.choices)
    at = models.DateTimeField("Date and time", default=timezone.now)
    minutes = models.PositiveSmallIntegerField("Length in minutes", null=True, blank=True)
    people = models.CharField("Who took part", max_length=300, blank=True)
    subject = models.CharField(max_length=250)
    body = EncryptedTextField("Attendance note", blank=True)
    sender = models.EmailField(blank=True)
    message_id = models.CharField(max_length=300, null=True, blank=True, unique=True)
    is_ignored = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at"]


# --- Module 5 -----------------------------------------------------------------

class TimeEntry(UUIDModel):
    matter = models.ForeignKey("clients.Matter", on_delete=models.PROTECT, related_name="time_entries")
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="time_entries")
    date = models.DateField(default=timezone.localdate)
    minutes = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    is_billable = models.BooleanField("Billable", default=True)
    # Copied from the fee earner when recorded, so a later rate change leaves old time alone.
    hourly_rate = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    narrative = models.CharField(max_length=500)
    communication = models.OneToOneField(
        Communication, null=True, blank=True, on_delete=models.PROTECT, related_name="time_entry"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]
        verbose_name_plural = "time entries"

    @property
    def units(self):
        """Six-minute units, part units rounded up."""
        return -(-self.minutes // UNIT_MINUTES)

    @property
    def hours(self):
        return Decimal(self.units) / 10

    @property
    def value(self):
        if not self.is_billable:
            return Decimal("0.00")
        return (self.hours * self.hourly_rate).quantize(Decimal("0.01"), ROUND_HALF_UP)
