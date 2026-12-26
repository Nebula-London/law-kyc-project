import uuid

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction


class UUIDModel(models.Model):
    """Random ids, because these appear in URLs that clients can see."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        abstract = True


class Counter(models.Model):
    """Gapless-enough numbering for client ids, safe under concurrency."""

    name = models.CharField(max_length=40, primary_key=True)
    value = models.PositiveIntegerField(default=0)

    @classmethod
    def next(cls, name):
        with transaction.atomic():
            cls.objects.get_or_create(name=name)
            row = cls.objects.select_for_update().get(name=name)
            row.value += 1
            row.save(update_fields=["value"])
            return row.value


class FirmSettings(models.Model):
    """One row holding everything an administrator can change in Settings."""

    firm_name = models.CharField(max_length=120, default="Example Legal Services")
    firm_address = models.TextField(blank=True)
    firm_phone = models.CharField("Telephone", max_length=40, blank=True)
    sra_number = models.CharField("SRA number", max_length=20, blank=True)
    team_email = models.EmailField(
        "Team mailbox",
        blank=True,
        help_text="Also receives client submission alerts. Leave blank to alert only the person responsible for the matter.",
    )

    sla_days = models.PositiveSmallIntegerField(
        "Target days for clients to respond", default=4, validators=[MinValueValidator(1), MaxValueValidator(60)]
    )
    reminders_enabled = models.BooleanField("Send automatic reminders", default=True)
    reminder_interval_days = models.PositiveSmallIntegerField(
        "Days between reminders", default=2, validators=[MinValueValidator(1), MaxValueValidator(30)],
        help_text="1 sends a reminder every day.",
    )
    reminder_max = models.PositiveSmallIntegerField(
        "Stop after this many automatic reminders", default=10, validators=[MaxValueValidator(60)]
    )
    reminder_hour = models.PositiveSmallIntegerField(
        "Hour of day to send reminders", default=9, validators=[MaxValueValidator(23)],
        help_text="24-hour clock, London time.",
    )
    reminder_weekends = models.BooleanField("Send reminders at weekends", default=False)

    submission_notice_minutes = models.PositiveSmallIntegerField(
        "Group client uploads into one alert for (minutes)", default=10, validators=[MaxValueValidator(240)],
        help_text="0 sends an email to the legal team for every document.",
    )
    rejection_notice_minutes = models.PositiveSmallIntegerField(
        "Group rejections into one email for (minutes)", default=5, validators=[MaxValueValidator(240)],
        help_text="0 emails the client the moment a document is rejected. A short delay also leaves time to undo a slip.",
    )

    client_folder_template = models.CharField(
        "Client folder", max_length=200, default="/Clients/{client_id}_{client_name}"
    )
    matter_folder_template = models.CharField("Matter sub-folder", max_length=200, default="{case_ref}")
    file_name_template = models.CharField(
        "Document file name", max_length=200, default="{client_id}_{document_type}_{date}_v{version}"
    )
    docket_folder = models.CharField("Information form sub-folder", max_length=100, default="Client Information Form")
    docket_name_template = models.CharField(
        "Information form file name", max_length=200, default="{client_id}_Client-Information-Form_{date}_v{version}"
    )

    file_review_months = models.PositiveSmallIntegerField(
        "Months between file reviews", default=3, validators=[MinValueValidator(1), MaxValueValidator(24)]
    )
    deadline_alert_days = models.CharField(
        "Days before a deadline to alert", max_length=60, default="30, 14, 7, 1"
    )
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)


class AuditEvent(models.Model):
    """Append-only history. A database trigger rejects UPDATE and DELETE."""

    at = models.DateTimeField(auto_now_add=True, db_index=True)
    actor_kind = models.CharField(max_length=10)  # staff | client | system
    actor = models.CharField(max_length=200)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    matter = models.ForeignKey(
        "clients.Matter", null=True, blank=True, on_delete=models.PROTECT, related_name="audit_events"
    )
    action = models.CharField(max_length=60, db_index=True)
    summary = models.CharField(max_length=500)
    data = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-at", "-id"]
