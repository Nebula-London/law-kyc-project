from django import forms
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.db.models import Q

from accounts.models import User, normalise_mobile
from clients.models import Client, Matter
from core.models import FirmSettings
from documents import naming
from documents.models import DocumentCategory, DocumentGroup, DocumentGroupItem, DocumentType
from intake import schema
from intake.models import RouteTemplate
from practice.models import Communication, Deadline, LetterTemplate, MatterOpening, TimeEntry


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%d", **kwargs)


class DateTimeInput(forms.DateTimeInput):
    input_type = "datetime-local"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%dT%H:%M", **kwargs)


class LoginForm(AuthenticationForm):
    error_messages = {"invalid_login": "That username and password do not match.", "inactive": "This account is closed."}


class CodeForm(forms.Form):
    code = forms.CharField(
        label="Six-digit code", max_length=12,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "autofocus": True, "class": "code"}),
    )


class ClientForm(forms.ModelForm):
    class Meta:
        model = Client
        fields = ["first_name", "last_name", "email", "phone", "assigned_to"]
        labels = {"assigned_to": "Assigned to"}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        if not user.is_firm_admin:
            del self.fields["assigned_to"]  # a new client is linked to whoever creates it
            return
        field = self.fields["assigned_to"]
        able = Q(is_firm_admin=True) | Q(role__in=[User.Role.SOLICITOR, User.Role.CONSULTANT])
        field.queryset = User.objects.filter(able, is_active=True) | User.objects.filter(pk=self.instance.assigned_to_id)
        field.label_from_instance = lambda u: f"{u.username} ({u.display_name}, {u.get_role_display()})"
        field.required = True
        field.help_text = "Only this person and administrators can see the client."
        if self.instance.assigned_to_id is None:
            field.initial = user.pk

    def clean_phone(self):
        phone = self.cleaned_data["phone"].strip()
        if sum(c.isdigit() for c in phone) < 7:
            raise ValidationError("Enter a full telephone number.")
        return phone


class MatterForm(forms.ModelForm):
    group = forms.ModelChoiceField(
        DocumentGroup.objects.filter(is_archived=False), label="Type of case",
        empty_label="Choose a type of case",
        help_text="Fills in the document list and information form. You can change both on the next screen.",
    )

    class Meta:
        model = Matter
        fields = ["case_reference"]

    def clean_case_reference(self):
        reference = self.cleaned_data["case_reference"].strip()
        if Matter.objects.filter(case_reference__iexact=reference).exclude(pk=self.instance.pk).exists():
            raise ValidationError("Another matter already uses this case reference.")
        return reference


class MatterSettingsForm(forms.ModelForm):
    class Meta:
        model = Matter
        fields = ["title", "due_on", "auto_reminders", "reminder_interval_days"]
        widgets = {"due_on": DateInput()}


class FirmForm(forms.ModelForm):
    class Meta:
        model = FirmSettings
        fields = ["firm_name", "firm_address", "firm_phone", "sra_number", "team_email", "sla_days"]
        widgets = {"firm_address": forms.Textarea(attrs={"rows": 3})}


class RemindersForm(forms.ModelForm):
    class Meta:
        model = FirmSettings
        fields = ["reminders_enabled", "reminder_interval_days", "reminder_max", "reminder_hour", "reminder_weekends",
                  "review_notice_minutes", "deadline_alert_days", "file_review_months"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if 3 not in settings.OPTIONAL_MODULES:
            del self.fields["deadline_alert_days"], self.fields["file_review_months"]

    def clean_deadline_alert_days(self):
        value = self.cleaned_data["deadline_alert_days"]
        days = [part.strip() for part in value.split(",")]
        if not all(d.isdigit() and int(d) <= 365 for d in days):
            raise ValidationError("Enter whole numbers separated by commas, such as 30, 14, 7, 1.")
        return ", ".join(days)


class NamingForm(forms.ModelForm):
    class Meta:
        model = FirmSettings
        fields = ["client_folder_template", "matter_folder_template", "file_name_template", "docket_folder", "docket_name_template"]

    def _check(self, name, allowed, required):
        value = self.cleaned_data[name].strip()
        naming.validate_template(value, allowed, required)
        return value

    def clean_client_folder_template(self):
        return self._check("client_folder_template", {"client_id", "client_name"}, {"client_id"})

    def clean_matter_folder_template(self):
        return self._check("matter_folder_template", {"case_ref"}, {"case_ref"})

    def clean_file_name_template(self):
        value = self._check("file_name_template", naming.FILE_TOKENS, {"version"})
        # Without one of these, two documents on a case could end up with the same name.
        if not {"doc_id", "document_type"} & naming.tokens_in(value):
            raise ValidationError("This template must contain {doc_id} or {document_type}.")
        if "/" in value:
            raise ValidationError("A file name cannot contain /.")
        return value

    def clean_docket_name_template(self):
        value = self._check("docket_name_template", naming.FILE_TOKENS - {"category", "document_type", "doc_id"}, {"version"})
        if "/" in value:
            raise ValidationError("A file name cannot contain /.")
        return value


class CategoryForm(forms.ModelForm):
    class Meta:
        model = DocumentCategory
        fields = ["name", "description", "position"]


class DocumentTypeForm(forms.ModelForm):
    groups = forms.ModelMultipleChoiceField(
        DocumentGroup.objects.filter(is_archived=False), required=False, widget=forms.CheckboxSelectMultiple,
        label="Ask for this document in",
    )

    class Meta:
        model = DocumentType
        fields = ["category", "name", "short_name", "is_mandatory", "guidance", "position"]
        widgets = {"guidance": forms.Textarea(attrs={"rows": 8})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial["groups"] = list(self.instance.groups.values_list("pk", flat=True))

    def save(self, commit=True):
        doc_type = super().save(commit)
        chosen = self.cleaned_data["groups"]
        # Archived groups are not on the form, so their contents are left alone.
        doc_type.group_items.filter(group__is_archived=False).exclude(group__in=chosen).delete()
        for group in chosen:
            DocumentGroupItem.objects.get_or_create(group=group, document_type=doc_type, defaults={"is_mandatory": doc_type.is_mandatory})
        return doc_type


class GroupForm(forms.ModelForm):
    class Meta:
        model = DocumentGroup
        fields = ["name", "route", "position"]


class RouteForm(forms.ModelForm):
    sections = forms.MultipleChoiceField(choices=schema.TOGGLES, widget=forms.CheckboxSelectMultiple, label="Sections on by default")

    class Meta:
        model = RouteTemplate
        fields = ["name", "sections", "address_years", "travel_years", "rolling_limit", "total_limit", "final_year_limit", "count_travel_days"]


class StaffForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["first_name", "last_name", "username", "email", "mobile", "role", "is_firm_admin", "hourly_rate", "is_active"]
        labels = {"is_active": "Can sign in"}
        help_texts = {"is_active": "", "username": ""}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("first_name", "last_name"):
            self.fields[name].required = True
        self.fields["mobile"].required = settings.SMS_BACKEND == "twilio"
        if 5 not in settings.OPTIONAL_MODULES:
            del self.fields["hourly_rate"]

    def clean_mobile(self):
        mobile = self.cleaned_data["mobile"]
        return normalise_mobile(mobile) if mobile else ""


# --- Modules 3 to 5 --------------------------------------------------------------

class LetterTemplateForm(forms.ModelForm):
    class Meta:
        model = LetterTemplate
        fields = ["name", "body", "needs_acceptance", "send_with_invitation", "is_archived"]
        labels = {"is_archived": "Archived"}
        widgets = {"body": forms.Textarea(attrs={"rows": 20})}


class OpeningForm(forms.ModelForm):
    class Meta:
        model = MatterOpening
        fields = ["conflict_checked", "identity_verified", "funds_checked", "sanctions_checked", "risk", "fee_basis", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 4})}


class DeadlineForm(forms.ModelForm):
    class Meta:
        model = Deadline
        fields = ["kind", "description", "date", "tell_client_email", "tell_client_post"]
        widgets = {"date": DateInput()}


class CommunicationForm(forms.ModelForm):
    record_time = forms.BooleanField(label="Also record this as time", required=False)
    billable = forms.BooleanField(label="Billable", required=False, initial=True)

    class Meta:
        model = Communication
        fields = ["kind", "at", "minutes", "people", "subject", "body"]
        widgets = {"at": DateTimeInput(), "body": forms.Textarea(attrs={"rows": 6})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].choices = [c for c in Communication.Kind.choices if c[0] != "email_in"]
        if 5 not in settings.OPTIONAL_MODULES:
            del self.fields["record_time"], self.fields["billable"]

    def clean(self):
        data = super().clean()
        if data.get("record_time") and not data.get("minutes"):
            self.add_error("minutes", "Enter the length so that time can be recorded.")
        return data


class MessageForm(forms.Form):
    subject = forms.CharField(max_length=200)
    body = forms.CharField(label="Message", widget=forms.Textarea(attrs={"rows": 8}))


class TimeForm(forms.ModelForm):
    class Meta:
        model = TimeEntry
        fields = ["date", "minutes", "is_billable", "narrative"]
        widgets = {"date": DateInput()}
        labels = {"narrative": "What was done", "minutes": "Minutes"}
        help_texts = {"minutes": "Recorded in six-minute units, rounded up."}
