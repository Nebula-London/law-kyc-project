import django.core.validators
from django.db import migrations, models

OLD_FILE = "{client_id}_{document_type}_{date}_v{version}"
NEW_FILE = "{case_ref}_{client_name}_{doc_id}-{document_type}_v{version}_{date}"
OLD_FORM = "{client_id}_Client-Information-Form_{date}_v{version}"
NEW_FORM = "{case_ref}_{client_name}_Client-Information-Form_v{version}_{date}"


def new_naming_rule(apps, schema_editor):
    """Only where the original rule is still in use. A rule the firm wrote itself is left alone."""
    firm = apps.get_model("core", "FirmSettings").objects
    firm.filter(file_name_template=OLD_FILE).update(file_name_template=NEW_FILE)
    firm.filter(docket_name_template=OLD_FORM).update(docket_name_template=NEW_FORM)


class Migration(migrations.Migration):
    dependencies = [("core", "0002_audit_append_only")]
    operations = [
        migrations.RemoveField("firmsettings", "submission_notice_minutes"),
        migrations.RenameField("firmsettings", "rejection_notice_minutes", "review_notice_minutes"),
        migrations.AlterField("firmsettings", "review_notice_minutes", models.PositiveSmallIntegerField(
            default=5, validators=[django.core.validators.MaxValueValidator(240)],
            help_text="The client gets one email, once nothing on the case is left to review. The wait leaves time to undo a slip.",
            verbose_name="Minutes to wait before emailing review results to the client")),
        migrations.AlterField("firmsettings", "file_name_template", models.CharField(
            default=NEW_FILE, max_length=200, verbose_name="Document file name")),
        migrations.AlterField("firmsettings", "docket_name_template", models.CharField(
            default=NEW_FORM, max_length=200, verbose_name="Information form file name")),
        migrations.RunPython(new_naming_rule, migrations.RunPython.noop, elidable=False),
    ]
