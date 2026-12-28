from django.db import migrations


def assign(apps, schema_editor):
    """Existing clients go to the person responsible for their newest matter, or
    to whoever created them if they have none. Their other matters follow."""
    Client = apps.get_model("clients", "Client")
    for client in Client.objects.filter(assigned_to=None):
        newest = client.matters.order_by("-created_at").first()
        client.assigned_to_id = newest.responsible_id if newest else client.created_by_id
        client.save(update_fields=["assigned_to"])
        if newest:
            client.matters.exclude(responsible_id=client.assigned_to_id).update(responsible_id=client.assigned_to_id)


class Migration(migrations.Migration):
    dependencies = [("clients", "0003_client_assigned_to")]
    operations = [migrations.RunPython(assign, migrations.RunPython.noop)]
