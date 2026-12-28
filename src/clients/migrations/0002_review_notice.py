from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("clients", "0001_initial")]
    operations = [migrations.RenameField("matter", "rejection_notice_at", "review_notice_at")]
