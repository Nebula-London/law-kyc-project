from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from core.models import Counter, FirmSettings, UUIDModel


class ClientQuerySet(models.QuerySet):
    def for_user(self, user):
        """The one place that decides who may see a client: administrators see
        everyone, a Solicitor or Consultant sees only clients assigned to them."""
        if user.is_firm_admin:
            return self
        return self.filter(assigned_to=user) if user.can_have_clients else self.none()


class Client(UUIDModel):
    number = models.PositiveIntegerField(unique=True, editable=False)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    email = models.EmailField("Primary email address", db_index=True)
    phone = models.CharField("Contact telephone number", max_length=30)
    folder = models.CharField(max_length=400, editable=False, default="")
    # Raising this number cancels every link already sent to the client.
    link_version = models.PositiveIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    # Set to whoever creates the client. Only an administrator can move a client to someone else.
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="clients")

    objects = ClientQuerySet.as_manager()

    class Meta:
        ordering = ["last_name", "first_name"]

    def __str__(self):
        return self.full_name

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    @property
    def code(self):
        return f"CL-{self.number:05d}"

    def save(self, *args, **kwargs):
        if self.number is None:
            self.number = Counter.next("client")
        self.email = self.email.strip().lower()
        super().save(*args, **kwargs)


class MatterQuerySet(models.QuerySet):
    def for_user(self, user):
        return self.filter(client__in=Client.objects.for_user(user)) if not user.is_firm_admin else self

    def open(self):
        return self.exclude(status=Matter.Status.CLOSED)

    def visible_to_clients(self):
        return self.filter(status=Matter.Status.OPEN)


class Matter(UUIDModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Not sent yet"
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="matters")
    case_reference = models.CharField(max_length=60, unique=True)
    title = models.CharField("Matter type", max_length=150)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    # Always the person the client is assigned to. clients.services keeps the two together.
    responsible = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="matters",
        verbose_name="Person responsible",
    )
    folder = models.CharField(max_length=400, editable=False, default="")
    folder_ready_at = models.DateTimeField(null=True, blank=True, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    invited_at = models.DateTimeField(null=True, blank=True)
    due_on = models.DateField("Client target date", null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    auto_reminders = models.BooleanField("Automatic reminders", default=True)
    reminder_interval_days = models.PositiveSmallIntegerField(
        "Days between reminders", null=True, blank=True, help_text="Leave blank to use the firm's setting."
    )
    reminders_sent = models.PositiveSmallIntegerField(default=0)
    last_reminder_at = models.DateTimeField(null=True, blank=True)
    next_reminder_at = models.DateTimeField(null=True, blank=True, db_index=True)

    submission_notice_at = models.DateTimeField(null=True, blank=True, db_index=True)
    review_notice_at = models.DateTimeField(null=True, blank=True, db_index=True)

    objects = MatterQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.case_reference} {self.client.full_name}"

    @property
    def is_overdue(self):
        return bool(self.due_on and self.status == self.Status.OPEN and self.due_on < timezone.localdate())

    @property
    def days_overdue(self):
        return (timezone.localdate() - self.due_on).days if self.is_overdue else 0

    def reminder_interval(self, firm=None):
        return self.reminder_interval_days or (firm or FirmSettings.load()).reminder_interval_days

    def plan_next_reminder(self, firm=None, start=None):
        """Next reminder slot: N days on, at the firm's hour, skipping weekends if asked."""
        firm = firm or FirmSettings.load()
        when = timezone.localtime(start or timezone.now()) + timedelta(days=self.reminder_interval(firm))
        when = when.replace(hour=firm.reminder_hour, minute=0, second=0, microsecond=0)
        while not firm.reminder_weekends and when.weekday() >= 5:
            when += timedelta(days=1)
        self.next_reminder_at = when
        return when
