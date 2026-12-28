from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0003_one_email_each_way_and_file_names")]
    operations = [
        migrations.AlterField("firmsettings", "team_email", models.EmailField(
            blank=True, max_length=254, verbose_name="Team mailbox",
            help_text="Also receives client submission alerts for every client, so whoever reads this mailbox sees all client names. "
                      "Leave blank to alert only the person each client is assigned to.")),
    ]
