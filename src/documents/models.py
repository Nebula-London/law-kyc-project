from django.conf import settings
from django.db import models
from django.db.models import Q

from core.models import UUIDModel


class DocumentCategory(models.Model):
    """A filing category (Proof of Identity). Each one becomes a Dropbox sub-folder."""

    name = models.CharField(max_length=100, unique=True)
    description = models.CharField("Explanation shown to clients", max_length=300, blank=True)
    position = models.PositiveSmallIntegerField(default=0)
    is_archived = models.BooleanField(default=False)

    class Meta:
        ordering = ["position", "name"]
        verbose_name_plural = "document categories"

    def __str__(self):
        return self.name


class DocumentType(models.Model):
    category = models.ForeignKey(DocumentCategory, on_delete=models.PROTECT, related_name="types")
    name = models.CharField(max_length=120)
    short_name = models.CharField(
        "Name used in file names", max_length=60, blank=True,
        help_text="Leave blank to use the full name.",
    )
    guidance = models.TextField(
        "Upload guidance for clients", blank=True,
        help_text="What to send, how recent it must be, which pages are needed.",
    )
    is_mandatory = models.BooleanField("Mandatory by default", default=True)
    position = models.PositiveSmallIntegerField(default=0)
    is_archived = models.BooleanField(default=False)

    class Meta:
        ordering = ["category__position", "position", "name"]
        constraints = [models.UniqueConstraint(fields=["category", "name"], name="unique_type_per_category")]

    def __str__(self):
        return self.name


class DocumentGroup(models.Model):
    """A ready-made checklist for a type of case (Immigration - Spouse Visa)."""

    name = models.CharField(max_length=120, unique=True)
    route = models.ForeignKey(
        "intake.RouteTemplate", null=True, blank=True, on_delete=models.SET_NULL, related_name="document_groups",
        verbose_name="Questionnaire", help_text="Leave blank when this type of case needs no information form.",
    )
    position = models.PositiveSmallIntegerField(default=0)
    is_archived = models.BooleanField(default=False)
    types = models.ManyToManyField(DocumentType, through="DocumentGroupItem", related_name="groups")

    class Meta:
        ordering = ["position", "name"]

    def __str__(self):
        return self.name


class DocumentGroupItem(models.Model):
    group = models.ForeignKey(DocumentGroup, on_delete=models.CASCADE, related_name="items")
    document_type = models.ForeignKey(DocumentType, on_delete=models.CASCADE, related_name="group_items")
    is_mandatory = models.BooleanField(default=True)

    class Meta:
        ordering = ["document_type__category__position", "document_type__position"]
        constraints = [models.UniqueConstraint(fields=["group", "document_type"], name="unique_type_per_group")]


class MatterDocumentQuerySet(models.QuerySet):
    def active(self):
        return self.filter(is_withdrawn=False)

    def for_client_action(self):
        return self.active().filter(status__in=[MatterDocument.Status.PENDING, MatterDocument.Status.REJECTED])


class MatterDocument(UUIDModel):
    """One document asked for on one matter. Wording is copied in when it is
    requested, so later edits in Settings never change what a client was asked."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        UNDER_REVIEW = "under_review", "Under review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    matter = models.ForeignKey("clients.Matter", on_delete=models.PROTECT, related_name="documents")
    document_type = models.ForeignKey(DocumentType, null=True, blank=True, on_delete=models.PROTECT)
    category = models.ForeignKey(DocumentCategory, on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    file_label = models.CharField(max_length=60)
    guidance = models.TextField(blank=True)
    is_mandatory = models.BooleanField(default=True)
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.PENDING, db_index=True)
    is_withdrawn = models.BooleanField(default=False)
    # Numbers the documents on one case (D01, D02...). It never changes and is part of the file name.
    number = models.PositiveSmallIntegerField(editable=False)
    draft_note = models.CharField("Note saved by the client, not submitted yet", max_length=500, blank=True)
    position = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = MatterDocumentQuerySet.as_manager()

    class Meta:
        ordering = ["category__position", "position", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["matter", "document_type"], condition=Q(document_type__isnull=False),
                name="one_request_per_type",
            ),
            # File names are built from this label, so it has to be unique on the matter.
            models.UniqueConstraint(fields=["matter", "file_label"], name="unique_label_per_matter"),
            models.UniqueConstraint(fields=["matter", "number"], name="unique_number_per_matter"),
        ]

    def __str__(self):
        return self.name

    @property
    def doc_id(self):
        return f"D{self.number:02d}"

    @property
    def latest(self):
        return self.submissions.order_by("-version").first()

    @property
    def can_upload(self):
        return not self.is_withdrawn and self.status != self.Status.APPROVED


class Submission(UUIDModel):
    """One version (v1, v2...) of a document. It can hold several files."""

    class Decision(models.TextChoices):
        WAITING = "waiting", "Waiting for review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        REPLACED = "replaced", "Replaced by the client before review"

    document = models.ForeignKey(MatterDocument, on_delete=models.PROTECT, related_name="submissions")
    version = models.PositiveSmallIntegerField()
    decision = models.CharField(max_length=10, choices=Decision.choices, default=Decision.WAITING, db_index=True)
    note = models.CharField("Note from the client", max_length=500, blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    submitted_by = models.EmailField()
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.TextField(blank=True)
    staff_told_at = models.DateTimeField(null=True, blank=True)
    client_told_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(fields=["document", "version"], name="unique_version"),
            models.CheckConstraint(
                condition=~Q(decision="rejected") | ~Q(reason=""), name="rejection_needs_reason"
            ),
        ]


class StoredFile(UUIDModel):
    """Any file held for a matter.

    target_path is where the file should be in Dropbox and cloud_path is where it
    is. The sync task closes the gap (upload or move), so a failed or repeated
    run always ends in the same place.
    """

    class Sync(models.TextChoices):
        STAGED = "staged", "Saved by the client, not submitted"
        PENDING = "pending", "Waiting to sync"
        SYNCED = "synced", "In Dropbox"
        FAILED = "failed", "Sync failed, retrying"
        ARCHIVED = "archived", "In the case archive"
        PURGED = "purged", "Deleted"

    matter = models.ForeignKey("clients.Matter", on_delete=models.PROTECT, related_name="files")
    document = models.ForeignKey(
        MatterDocument, null=True, blank=True, on_delete=models.PROTECT, related_name="files"
    )
    submission = models.ForeignKey(Submission, null=True, blank=True, on_delete=models.PROTECT, related_name="files")
    position = models.PositiveSmallIntegerField(default=1)
    original_name = models.CharField(max_length=255)
    file_name = models.CharField(max_length=255, blank=True)
    content_type = models.CharField(max_length=60)
    size = models.PositiveIntegerField()
    pages = models.PositiveSmallIntegerField(default=1)
    sha256 = models.CharField(max_length=64)
    converted_from = models.CharField(max_length=60, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    local_name = models.CharField(max_length=80, blank=True)
    target_path = models.CharField(max_length=700, blank=True)
    cloud_path = models.CharField(max_length=700, blank=True)
    sync = models.CharField(max_length=10, choices=Sync.choices, default=Sync.STAGED, db_index=True)
    sync_attempts = models.PositiveIntegerField(default=0)
    sync_error = models.CharField(max_length=500, blank=True)
    synced_at = models.DateTimeField(null=True, blank=True)
    archive_name = models.CharField("Path inside the case archive", max_length=700, blank=True)

    class Meta:
        ordering = ["position", "created_at"]

    @property
    def extension(self):
        return {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png"}[self.content_type]

    @property
    def is_image(self):
        return self.content_type.startswith("image/")


class CaseArchive(UUIDModel):
    """What happened to a case's files when it was closed.

    Every step can be repeated, so a restart part-way through is harmless.
    Originals are only removed once the ZIP has been stored and checked.
    """

    class State(models.TextChoices):
        ZIPPING = "zipping", "Files are being zipped"
        CLEANING = "cleaning", "Removing the separate copies"
        READY = "ready", "Archived"
        RESTORING = "restoring", "Files are being restored"
        RESTORED = "restored", "Restored"
        PURGING = "purging", "Files are being deleted"
        PURGED = "purged", "Deleted"

    WORKING = (State.ZIPPING, State.CLEANING, State.RESTORING, State.PURGING)

    matter = models.OneToOneField("clients.Matter", on_delete=models.PROTECT, related_name="archive")
    state = models.CharField(max_length=10, choices=State.choices, db_index=True)
    cloud_path = models.CharField(max_length=700, blank=True)
    replaces_path = models.CharField(max_length=700, blank=True)
    size = models.PositiveBigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True)
    file_count = models.PositiveIntegerField(default=0)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    requested_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=500, blank=True)

    @property
    def is_working(self):
        return self.state in self.WORKING

    @property
    def can_download(self):
        return self.state in (self.State.CLEANING, self.State.READY) and bool(self.cloud_path)
