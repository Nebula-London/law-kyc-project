from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("documents", "0004_carry_over_live_data")]
    operations = [
        migrations.AlterField("matterdocument", "number", models.PositiveSmallIntegerField(editable=False)),
        migrations.AddConstraint("matterdocument", models.UniqueConstraint(
            fields=("matter", "number"), name="unique_number_per_matter")),
    ]
