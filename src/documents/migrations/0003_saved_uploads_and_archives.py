import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

SYNC = [
    ("staged", "Saved by the client, not submitted"), ("pending", "Waiting to sync"), ("synced", "In Dropbox"),
    ("failed", "Sync failed, retrying"), ("archived", "In the case archive"), ("purged", "Deleted"),
]
STATES = [
    ("zipping", "Files are being zipped"), ("cleaning", "Removing the separate copies"), ("ready", "Archived"),
    ("restoring", "Files are being restored"), ("restored", "Restored"), ("purging", "Files are being deleted"), ("purged", "Deleted"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0002_initial"), ("clients", "0002_review_notice"), migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField("matterdocument", "number", models.PositiveSmallIntegerField(editable=False, null=True)),
        migrations.AddField("matterdocument", "draft_note", models.CharField(
            blank=True, default="", max_length=500, verbose_name="Note saved by the client, not submitted yet"), preserve_default=False),
        migrations.AddField("storedfile", "archive_name", models.CharField(
            blank=True, default="", max_length=700, verbose_name="Path inside the case archive"), preserve_default=False),
        migrations.AlterField("storedfile", "sync", models.CharField(choices=SYNC, db_index=True, default="staged", max_length=10)),
        migrations.CreateModel("CaseArchive", [
            ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
            ("state", models.CharField(choices=STATES, db_index=True, max_length=10)),
            ("cloud_path", models.CharField(blank=True, max_length=700)),
            ("replaces_path", models.CharField(blank=True, max_length=700)),
            ("size", models.PositiveBigIntegerField(default=0)),
            ("sha256", models.CharField(blank=True, max_length=64)),
            ("file_count", models.PositiveIntegerField(default=0)),
            ("requested_at", models.DateTimeField()),
            ("finished_at", models.DateTimeField(blank=True, null=True)),
            ("claimed_at", models.DateTimeField(blank=True, null=True)),
            ("error", models.CharField(blank=True, max_length=500)),
            ("matter", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="archive", to="clients.matter")),
            ("requested_by", models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
        ], options={"abstract": False}),
    ]
