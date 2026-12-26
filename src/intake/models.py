from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from core.crypto import EncryptedJSONField, EncryptedTextField
from core.models import UUIDModel

from . import schema


class RouteTemplate(models.Model):
    """A visa route: which sections it starts with, and the limits its calculators use."""

    key = models.SlugField(unique=True, editable=False)
    name = models.CharField(max_length=80)
    sections = models.JSONField(default=list)
    address_years = models.PositiveSmallIntegerField(
        "Years of address history", default=5, validators=[MinValueValidator(1), MaxValueValidator(20)]
    )
    travel_years = models.PositiveSmallIntegerField(
        "Qualifying period for travel (years)", default=5, validators=[MinValueValidator(1), MaxValueValidator(20)]
    )
    rolling_limit = models.PositiveSmallIntegerField(
        "Most days away in any 12 months", null=True, blank=True, help_text="Leave blank if the route has no such limit."
    )
    total_limit = models.PositiveSmallIntegerField("Most days away in the whole period", null=True, blank=True)
    final_year_limit = models.PositiveSmallIntegerField("Most days away in the last 12 months", null=True, blank=True)
    count_travel_days = models.BooleanField(
        "Count the days of departure and return as days away", default=False
    )
    position = models.PositiveSmallIntegerField(default=0)
    is_archived = models.BooleanField(default=False)

    class Meta:
        ordering = ["position", "name"]

    def __str__(self):
        return self.name

    @property
    def has_limits(self):
        return any(v is not None for v in (self.rolling_limit, self.total_limit, self.final_year_limit))


class Questionnaire(UUIDModel):
    class Status(models.TextChoices):
        OPEN = "open", "In progress"
        SUBMITTED = "submitted", "Submitted, awaiting review"
        QUERIED = "queried", "Questions sent back to client"
        ACCEPTED = "accepted", "Accepted"

    matter = models.OneToOneField("clients.Matter", on_delete=models.PROTECT, related_name="questionnaire")
    route = models.ForeignKey(RouteTemplate, on_delete=models.PROTECT)
    schema_version = models.PositiveSmallIntegerField(default=schema.SCHEMA_VERSION)
    sections = models.JSONField(default=list)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True)
    progress = models.PositiveSmallIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    saved_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    @property
    def waiting_on_client(self):
        return self.status in (self.Status.OPEN, self.Status.QUERIED)

    @property
    def status_line(self):
        if self.status == self.Status.OPEN:
            return "Form not started" if self.started_at is None else f"Form {self.progress}% complete"
        return self.get_status_display()


class Answer(models.Model):
    questionnaire = models.ForeignKey(Questionnaire, on_delete=models.PROTECT, related_name="answers")
    key = models.CharField(max_length=40)
    value = EncryptedJSONField(null=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["questionnaire", "key"], name="one_answer_per_question")]


class AnswerFlag(models.Model):
    """A question sent back to the client for clarification."""

    questionnaire = models.ForeignKey(Questionnaire, on_delete=models.PROTECT, related_name="flags")
    key = models.CharField(max_length=40)
    message = EncryptedTextField()
    answer_before = EncryptedJSONField(null=True)
    raised_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    raised_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["raised_at"]

    @property
    def question(self):
        return schema.QUESTIONS[self.key]


class Docket(UUIDModel):
    """What the client declared, frozen at the moment they submitted it."""

    questionnaire = models.ForeignKey(Questionnaire, on_delete=models.PROTECT, related_name="dockets")
    version = models.PositiveSmallIntegerField()
    snapshot = EncryptedJSONField()
    declared_name = models.CharField(max_length=200)
    declared_ip = models.GenericIPAddressField(null=True, blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    file = models.OneToOneField(
        "documents.StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="docket"
    )

    class Meta:
        ordering = ["-version"]
        constraints = [models.UniqueConstraint(fields=["questionnaire", "version"], name="unique_docket_version")]
