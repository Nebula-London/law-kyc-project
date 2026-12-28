from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]
    operations = [
        migrations.AlterField("user", "is_firm_admin", models.BooleanField(
            default=False, verbose_name="Administrator",
            help_text="Sees every client and matter, and can change settings, document groups and staff accounts.")),
    ]
