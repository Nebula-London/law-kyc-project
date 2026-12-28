"""The data migration, run against lists as they were before December 2026."""
from importlib import import_module

import pytest
from django.apps import apps
from django.utils import timezone

from documents.models import DocumentCategory, DocumentGroup, DocumentGroupItem, DocumentType, MatterDocument, Submission

migration = import_module("documents.migrations.0004_carry_over_live_data")


@pytest.fixture
def old_lists(reference):
    """Puts the reference data back the way installations already in use have it."""
    DocumentCategory.objects.filter(name="Certificates").update(name="Qualifications and English")
    address = DocumentCategory.objects.get(name="Proof of Address")
    DocumentType.objects.filter(category=address).delete()
    DocumentCategory.objects.filter(pk=address.pk).update(description=migration.OLD_ADDRESS_NOTE)
    old = [DocumentType.objects.create(category=address, name=n, position=i) for i, n in enumerate(migration.OLD_ADDRESS_TYPES)]
    child = DocumentType.objects.get(name="Child's Passport")
    child.group_items.all().delete()
    child.category = DocumentCategory.objects.get(name="Children and Dependants")
    child.save()
    ilr = DocumentGroup.objects.get(name="Immigration - ILR / Settlement")
    DocumentGroupItem.objects.create(group=ilr, document_type=old[0])
    own = DocumentType.objects.create(category=address, name="Firm's own document", guidance="Ours")
    DocumentGroupItem.objects.create(group=ilr, document_type=own)
    return ilr


def test_live_lists_are_brought_up_to_date(old_lists):
    migration.update_lists(apps, None)
    migration.update_lists(apps, None)  # harmless if repeated
    names = set(old_lists.types.values_list("name", flat=True))
    assert {"Proof of Address - Document 1", "Proof of Address - Document 2", "Child's Passport", "Firm's own document"} <= names
    assert "Council Tax Bill" not in names
    assert DocumentType.objects.get(name="Child's Passport").category.name == "Proof of Identity"
    assert DocumentCategory.objects.filter(name="Certificates").exists() and not DocumentCategory.objects.filter(name="Qualifications and English").exists()
    assert set(DocumentType.objects.filter(is_archived=True).values_list("name", flat=True)) == set(migration.OLD_ADDRESS_TYPES)
    assert DocumentType.objects.get(name="Firm's own document").guidance == "Ours"


def test_firm_edits_win(old_lists):
    DocumentCategory.objects.filter(name="Qualifications and English").update(name="Our certificates")
    DocumentCategory.objects.filter(name="Proof of Address").update(description="Our own words")
    migration.update_lists(apps, None)
    assert DocumentCategory.objects.filter(name="Our certificates").exists() and not DocumentCategory.objects.filter(name="Certificates").exists()
    assert DocumentCategory.objects.get(name="Proof of Address").description == "Our own words"


def test_past_approvals_are_not_announced_again(matter):
    document = matter.documents.first()
    when = timezone.now()
    row = Submission.objects.create(document=document, version=1, decision="approved", reviewed_at=when, submitted_by="priya@example.com")
    migration.past_approvals_are_old_news(apps, None)
    row.refresh_from_db()
    assert row.client_told_at == when


def test_numbers_follow_the_order_on_screen(matter):
    order = list(matter.documents.values_list("pk", flat=True))
    # Shift them out of the way first, because the numbers must stay unique.
    for pk in order:
        MatterDocument.objects.filter(pk=pk).update(number=MatterDocument.objects.get(pk=pk).number + 500)
    migration.number_documents(apps, None)
    assert list(matter.documents.values_list("number", flat=True)) == list(range(1, len(order) + 1))


def test_existing_clients_go_to_the_person_responsible(make_matter, solicitor):
    from clients.models import Client, Matter

    from .conftest import staff_member

    beth = staff_member("beth")
    matter = make_matter()
    Matter.objects.update(responsible=beth)  # an administrator had set the case up for her
    Client.objects.update(assigned_to=None)
    import_module("clients.migrations.0004_assign_existing_clients").assign(apps, None)
    assert Client.objects.get().assigned_to == beth
    assert Matter.objects.for_user(beth).get().pk == matter.pk
