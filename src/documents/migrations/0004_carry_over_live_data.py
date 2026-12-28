"""Brings an installation that is already in use up to the December 2026 changes.

Editing seed_reference.py alone would do nothing there, because seeding only
fills empty tables. Each step looks for the original content by name and skips
anything the firm has already renamed, archived or built itself. Cases already
under way keep the documents and wording their clients were sent.
"""
from django.db import migrations
from django.db.models import F

ACCEPTED = """- Council tax bill for this year
- Gas, electricity, water, landline or broadband bill from the last 3 months
- Bank or building society statement from the last 3 months
- Letter from HMRC, DWP, the NHS or your GP from the last 3 months
- Signed tenancy agreement, or latest mortgage statement
Mobile phone bills are not accepted."""
ADDRESS_DOCUMENTS = [
    ("Proof of Address - Document 1", "Proof-of-Address-1",
     "Send one of these. It must show your full name and current address.\n" + ACCEPTED),
    ("Proof of Address - Document 2", "Proof-of-Address-2",
     "Send a second document from this list, from a different organisation to document 1.\n" + ACCEPTED),
]
ADDRESS_NOTE = ("Two documents from different organisations, each showing your name and current address. For example: council tax bill, "
                "utility bill, bank statement, NHS or government letter, tenancy agreement or mortgage statement.")
OLD_ADDRESS_NOTE = "Recent letters or bills showing where you live."
OLD_ADDRESS_TYPES = ["Council Tax Bill", "Utility Bill", "GP or NHS Letter"]


def number_documents(apps, schema_editor):
    MatterDocument = apps.get_model("documents", "MatterDocument")
    last = {}
    rows = MatterDocument.objects.order_by("matter_id", "category__position", "position", "name", "created_at")
    for pk, matter in rows.values_list("pk", "matter_id"):
        last[matter] = last.get(matter, 0) + 1
        MatterDocument.objects.filter(pk=pk).update(number=last[matter])


def past_approvals_are_old_news(apps, schema_editor):
    """Approvals used to send no email, so none was marked as told. Without this,
    the first new-style email would list every approval ever made on the case."""
    apps.get_model("documents", "Submission").objects.filter(
        decision="approved", client_told_at=None).update(client_told_at=F("reviewed_at"))


def update_lists(apps, schema_editor):
    Category = apps.get_model("documents", "DocumentCategory")
    Type = apps.get_model("documents", "DocumentType")
    Group = apps.get_model("documents", "DocumentGroup")
    Item = apps.get_model("documents", "DocumentGroupItem")
    if not Category.objects.exists():
        return  # a new installation: seed_reference.py already has the new lists

    # "Qualifications and English" becomes "Certificates"
    if not Category.objects.filter(name="Certificates").exists():
        Category.objects.filter(name="Qualifications and English").update(name="Certificates")

    # Child's passport sits with the other passports, and is offered for ILR and citizenship
    identity = Category.objects.filter(name="Proof of Identity").first()
    child = Type.objects.filter(name="Child's Passport", category__name="Children and Dependants").first()
    if identity and child and not Type.objects.filter(category=identity, name=child.name).exists():
        child.category, child.position = identity, 2
        child.save(update_fields=["category", "position"])
        Type.objects.filter(category=identity, position__gte=2).exclude(pk=child.pk).update(position=F("position") + 1)
    child = child or Type.objects.filter(name="Child's Passport", category=identity).first()
    if child:
        for group in Group.objects.filter(route__key__in=["ilr", "citizenship", "citizenship-spouse"]):
            Item.objects.get_or_create(group=group, document_type=child, defaults={"is_mandatory": False})

    # Proof of address becomes two open documents, with notes on what is accepted
    address = Category.objects.filter(name="Proof of Address").first()
    if address:
        old = Type.objects.filter(category=address, name__in=OLD_ADDRESS_TYPES)
        new = [
            Type.objects.get_or_create(category=address, name=name, defaults={
                "short_name": short, "guidance": guidance, "is_mandatory": True, "position": position})[0]
            for position, (name, short, guidance) in enumerate(ADDRESS_DOCUMENTS)
        ]
        for group in Group.objects.filter(items__document_type__in=old).distinct():
            Item.objects.filter(group=group, document_type__in=old).delete()
            for doc_type in new:
                Item.objects.get_or_create(group=group, document_type=doc_type, defaults={"is_mandatory": True})
        old.update(is_archived=True)
        Category.objects.filter(pk=address.pk, description=OLD_ADDRESS_NOTE).update(description=ADDRESS_NOTE)


class Migration(migrations.Migration):
    dependencies = [("documents", "0003_saved_uploads_and_archives"), ("intake", "0001_initial")]
    operations = [
        migrations.RunPython(number_documents, migrations.RunPython.noop),
        migrations.RunPython(past_approvals_are_old_news, migrations.RunPython.noop),
        migrations.RunPython(update_lists, migrations.RunPython.noop),
    ]
