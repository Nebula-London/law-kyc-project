from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import User
from cloud.backends import CloudError, get_backend
from cloud.models import DropboxConnection
from core import audit
from core.models import FirmSettings
from documents import naming
from documents.models import DocumentCategory, DocumentGroup, DocumentGroupItem, DocumentType, StoredFile
from intake.models import RouteTemplate
from notifications.services import queue_email
from practice.models import LetterTemplate

from . import forms
from .access import admin_required, module_required
from .views_auth import password_link


def _save(request, form, what, target, *args):
    if request.method == "POST" and form.is_valid():
        form.save()
        if form.changed_data:
            audit.record("settings.changed", f"{what} changed: {', '.join(form.changed_data)}", request=request)
        messages.success(request, "Saved.")
        return redirect(target, *args)
    return None


@admin_required
def firm(request):
    form = forms.FirmForm(request.POST or None, instance=FirmSettings.load())
    return _save(request, form, "Firm details", "staff:settings") or render(
        request, "staff/settings/form.html", {"form": form, "tab": "firm", "title": "Firm details"})


@admin_required
def reminders(request):
    form = forms.RemindersForm(request.POST or None, instance=FirmSettings.load())
    return _save(request, form, "Reminders and alerts", "staff:settings_reminders") or render(
        request, "staff/settings/form.html", {"form": form, "tab": "reminders", "title": "Reminders and alerts"})


@admin_required
def file_names(request):
    form = forms.NamingForm(request.POST or None, instance=FirmSettings.load())
    done = _save(request, form, "File naming", "staff:settings_naming")
    if done:
        return done
    firm = FirmSettings.load()
    sample = naming.SAMPLE
    folder = firm.client_folder_template.format(**sample)
    sub = firm.matter_folder_template.format(**sample)
    return render(request, "staff/settings/naming.html", {
        "form": form, "tab": "naming", "title": "Folders and file names",
        "preview": [
            f"{folder}/{sub}/Proof of Identity/{firm.file_name_template.format(**sample)}.pdf",
            f"{folder}/{sub}/Proof of Identity/Archive/{firm.file_name_template.format(**{**sample, 'version': '0'})}.pdf",
            f"{folder}/{sub}/{firm.docket_folder}/{firm.docket_name_template.format(**sample)}.pdf",
        ],
    })


# --- Document categories, types and groups ---------------------------------------------

@admin_required
def categories(request):
    return render(request, "staff/settings/categories.html", {
        "tab": "documents", "title": "Document categories",
        "categories": DocumentCategory.objects.prefetch_related("types__groups"), "show_archived": request.GET.get("archived") == "1",
    })


@admin_required
def category_edit(request, pk=None):
    row = get_object_or_404(DocumentCategory, pk=pk) if pk else None
    form = forms.CategoryForm(request.POST or None, instance=row, initial=None if row else {"position": DocumentCategory.objects.count()})
    return _save(request, form, f"Category {row or 'added'}", "staff:settings_documents") or render(
        request, "staff/settings/form.html",
        {"form": form, "tab": "documents", "title": f"Edit {row.name}" if row else "New category", "back": "staff:settings_documents"})


@admin_required
def type_edit(request, pk=None):
    row = get_object_or_404(DocumentType, pk=pk) if pk else None
    form = forms.DocumentTypeForm(request.POST or None, instance=row, initial=None if row else {"category": request.GET.get("category")})
    if row is None:
        form.fields["category"].queryset = DocumentCategory.objects.filter(is_archived=False)
    return _save(request, form, f"Document {row or 'added'}", "staff:settings_documents") or render(
        request, "staff/settings/form.html",
        {"form": form, "tab": "documents", "title": f"Edit {row.name}" if row else "New document", "back": "staff:settings_documents",
         "note": "Changes apply to new requests. Clients who have already been asked keep the wording they were sent." if row else ""})


ARCHIVABLE = {"category": DocumentCategory, "type": DocumentType, "group": DocumentGroup, "route": RouteTemplate}


@admin_required
@require_POST
def archive(request, kind, pk):
    if kind not in ARCHIVABLE:
        raise Http404
    row = get_object_or_404(ARCHIVABLE[kind], pk=pk)
    row.is_archived = not row.is_archived
    row.save(update_fields=["is_archived"])
    word = "archived" if row.is_archived else "restored"
    audit.record("settings.changed", f"{row} {word}", request=request)
    messages.success(request, f"{row} {word}." + (" Existing matters are not affected." if row.is_archived else ""))
    return redirect({"group": "staff:settings_groups", "route": "staff:settings_routes"}.get(kind, "staff:settings_documents"))


@admin_required
@require_POST
def delete(request, kind, pk):
    """For mistakes and leftovers. Anything a case has used can only be archived."""
    if kind not in ("category", "type", "group"):
        raise Http404
    row = get_object_or_404(ARCHIVABLE[kind], pk=pk)
    name = str(row)
    try:
        with transaction.atomic():
            row.delete()
    except ProtectedError:
        reason = "it still has documents under it, or cases have used it" if kind == "category" else "cases have already used it"
        messages.error(request, f"{name} cannot be deleted because {reason}. Archive it instead.")
    else:
        audit.record("settings.changed", f"{name} deleted", request=request)
        messages.success(request, f"{name} deleted.")
    return redirect("staff:settings_groups" if kind == "group" else "staff:settings_documents")


@admin_required
def groups(request):
    return render(request, "staff/settings/groups.html", {
        "tab": "groups", "title": "Document groups",
        "groups": DocumentGroup.objects.select_related("route").prefetch_related("items__document_type"),
    })


@admin_required
def group_edit(request, pk=None):
    row = get_object_or_404(DocumentGroup, pk=pk) if pk else None
    form = forms.GroupForm(request.POST or None, instance=row, initial=None if row else {"position": DocumentGroup.objects.count()})
    if request.method == "POST" and form.is_valid():
        group = form.save()
        wanted = {int(i) for i in request.POST.getlist("doc") if i.isdigit()}
        group.items.exclude(document_type_id__in=wanted).delete()
        for doc_type in DocumentType.objects.filter(pk__in=wanted):
            DocumentGroupItem.objects.update_or_create(
                group=group, document_type=doc_type,
                defaults={"is_mandatory": request.POST.get(f"mandatory-{doc_type.pk}") == "1"})
        audit.record("settings.changed", f"Document group {group.name} saved with {len(wanted)} documents", request=request)
        messages.success(request, "Group saved.")
        return redirect("staff:settings_groups")
    items = {i.document_type_id: i for i in row.items.all()} if row else {}
    listing = []
    for category in DocumentCategory.objects.filter(is_archived=False).prefetch_related("types"):
        rows = [{"type": t, "checked": t.pk in items, "mandatory": items[t.pk].is_mandatory if t.pk in items else t.is_mandatory}
                for t in category.types.all() if not t.is_archived]
        if rows:
            listing.append({"category": category, "rows": rows})
    return render(request, "staff/settings/group_edit.html", {
        "form": form, "tab": "groups", "title": f"Edit {row.name}" if row else "New document group", "listing": listing})


@admin_required
def routes(request):
    return render(request, "staff/settings/routes.html", {"tab": "routes", "title": "Visa routes", "routes": RouteTemplate.objects.all()})


@admin_required
def route_edit(request, pk):
    row = get_object_or_404(RouteTemplate, pk=pk)
    form = forms.RouteForm(request.POST or None, instance=row)
    return _save(request, form, f"Visa route {row}", "staff:settings_routes") or render(
        request, "staff/settings/form.html",
        {"form": form, "tab": "routes", "title": f"Edit {row.name}", "back": "staff:settings_routes",
         "note": "Check these limits against the current Immigration Rules. They drive the absence figures on every open matter using this route."})


# --- Staff ------------------------------------------------------------------------------------

@admin_required
def staff_list(request):
    return render(request, "staff/settings/staff.html", {"tab": "staff", "title": "Staff accounts", "people": User.objects.order_by("-is_active", "first_name")})


@admin_required
def staff_edit(request, pk=None):
    row = get_object_or_404(User, pk=pk) if pk else None
    form = forms.StaffForm(request.POST or None, instance=row)
    if request.method == "POST" and form.is_valid():
        person = form.save(commit=False)
        others = User.objects.filter(is_firm_admin=True, is_active=True).exclude(pk=person.pk)
        if not (person.is_firm_admin and person.is_active) and not others.exists():
            form.add_error(None, "Keep at least one active administrator, or nobody will be able to change settings.")
        else:
            if row is None:
                person.set_unusable_password()
            person.save()
            if form.changed_data:
                audit.record("staff.saved", f"Account for {person.display_name} {'changed: ' + ', '.join(form.changed_data) if row else 'created'}", request=request)
            if row is None:
                _invite(person)
                messages.success(request, f"Account created. {person.email} has been sent a link to set a password.")
            else:
                messages.success(request, "Account saved.")
                left = person.clients.count()
                if left and not (person.is_active and person.can_have_clients):
                    messages.warning(request, f"{left} client{'s are' if left != 1 else ' is'} still assigned to {person.username}, who can no longer "
                                              "see them. Only administrators can. Open each client to assign them to someone else.")
            return redirect("staff:settings_staff")
    return render(request, "staff/settings/form.html", {
        "form": form, "tab": "staff", "title": f"Edit {row.display_name}" if row else "New staff account", "back": "staff:settings_staff"})


def _invite(person):
    queue_email("staff_invite", person.email, {"name": person.first_name, "username": person.username, "url": password_link(person)}, secret=True)


@admin_required
@require_POST
def staff_invite(request, pk):
    person = get_object_or_404(User, pk=pk, is_active=True)
    _invite(person)
    messages.success(request, f"A new password link has been sent to {person.email}.")
    return redirect("staff:settings_staff")


# --- Dropbox --------------------------------------------------------------------------------------

def _flow(request):
    from dropbox import DropboxOAuth2Flow

    return DropboxOAuth2Flow(
        consumer_key=settings.DROPBOX_APP_KEY, consumer_secret=settings.DROPBOX_APP_SECRET,
        redirect_uri=f"{settings.SITE_URL}/staff/settings/dropbox/return/", session=request.session,
        csrf_token_session_key="dropbox-state", token_access_type="offline",
    )


@admin_required
def dropbox_page(request):
    return render(request, "staff/settings/dropbox.html", {
        "tab": "dropbox", "title": "Dropbox", "connection": DropboxConnection.current(), "uses_dropbox": settings.CLOUD_BACKEND == "dropbox",
        "has_keys": bool(settings.DROPBOX_APP_KEY and settings.DROPBOX_APP_SECRET), "env_token": bool(settings.DROPBOX_REFRESH_TOKEN),
        "waiting": StoredFile.objects.filter(sync__in=["pending", "failed"]).select_related("matter__client")[:50],
        "redirect_uri": f"{settings.SITE_URL}/staff/settings/dropbox/return/",
    })


@admin_required
@require_POST
def dropbox_connect(request):
    if not (settings.DROPBOX_APP_KEY and settings.DROPBOX_APP_SECRET):
        messages.error(request, "Add DROPBOX_APP_KEY and DROPBOX_APP_SECRET to the server settings first.")
        return redirect("staff:settings_dropbox")
    return redirect(_flow(request).start())


@admin_required
def dropbox_return(request):
    import dropbox
    from dropbox import oauth

    try:
        result = _flow(request).finish(request.GET)
        client = dropbox.Dropbox(oauth2_refresh_token=result.refresh_token, app_key=settings.DROPBOX_APP_KEY,
                                 app_secret=settings.DROPBOX_APP_SECRET, timeout=30)
        account = client.users_get_current_account()
    except (oauth.BadRequestException, oauth.BadStateException, oauth.CsrfException, oauth.NotApprovedException,
            oauth.ProviderException, dropbox.exceptions.DropboxException) as exc:
        messages.error(request, f"Dropbox was not connected: {exc}")
        return redirect("staff:settings_dropbox")
    root = account.root_info
    DropboxConnection(
        refresh_token=result.refresh_token, account_name=account.name.display_name, account_email=account.email,
        root_namespace=root.root_namespace_id if root.root_namespace_id != root.home_namespace_id else "", connected_by=request.user,
    ).save()
    audit.record("dropbox.connected", f"Dropbox connected as {account.email}", request=request)
    messages.success(request, "Dropbox connected. Waiting files will sync within a couple of minutes.")
    return redirect("staff:settings_dropbox")


@admin_required
@require_POST
def dropbox_test(request):
    """Writes and reads back a small file, so permissions are proved rather than assumed."""
    try:
        backend = get_backend()
        path = backend.upload("/Clients/connection-test.txt", b"Example Legal Services portal connection test. Safe to delete.")
        backend.download(path)
        messages.success(request, f"{backend.label} works. A test file was written to {path}.")
    except CloudError as exc:
        messages.error(request, f"The test failed: {exc}")
    return redirect("staff:settings_dropbox")


@admin_required
@require_POST
def dropbox_retry(request):
    from cloud.tasks import sync_file

    rows = list(StoredFile.objects.filter(sync__in=["pending", "failed"]).values_list("pk", flat=True)[:200])
    for pk in rows:
        sync_file.delay(str(pk))
    messages.success(request, f"Trying {len(rows)} file{'s' if len(rows) != 1 else ''} again.")
    return redirect("staff:settings_dropbox")


# --- Letters (module 3) -------------------------------------------------------------------------------

@module_required(3)
@admin_required
def letter_templates(request):
    return render(request, "staff/settings/letters.html", {"tab": "letters", "title": "Letter templates", "letters": LetterTemplate.objects.all()})


@module_required(3)
@admin_required
def letter_template_edit(request, pk=None):
    row = get_object_or_404(LetterTemplate, pk=pk) if pk else None
    form = forms.LetterTemplateForm(request.POST or None, instance=row)
    return _save(request, form, f"Letter template {row or 'added'}", "staff:settings_letters") or render(
        request, "staff/settings/form.html",
        {"form": form, "tab": "letters", "title": f"Edit {row.name}" if row else "New letter template", "back": "staff:settings_letters"})
