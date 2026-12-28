import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


def normalise_mobile(value):
    """Return an E.164 number. UK numbers may be typed in the usual 07 form."""
    cleaned = re.sub(r"[\s().-]", "", value or "")
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    if cleaned.startswith("0"):
        cleaned = "+44" + cleaned[1:]
    if not re.fullmatch(r"\+[1-9]\d{7,14}", cleaned):
        raise ValidationError("Enter a mobile number such as 07700 900123 or +44 7700 900123.")
    return cleaned


class User(AbstractUser):
    class Role(models.TextChoices):
        SOLICITOR = "solicitor", "Solicitor"
        CONSULTANT = "consultant", "Consultant"
        LEGAL_ASSISTANT = "legal_assistant", "Legal Assistant"

    email = models.EmailField(unique=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.LEGAL_ASSISTANT)
    is_firm_admin = models.BooleanField(
        "Administrator", default=False,
        help_text="Sees every client and matter, and can change settings, document groups and staff accounts.",
    )
    mobile = models.CharField(
        max_length=20, blank=True, help_text="Sign-in codes are sent here by text message."
    )
    hourly_rate = models.DecimalField(max_digits=8, decimal_places=2, default=0)

    class Meta:
        ordering = ["first_name", "last_name"]

    @property
    def display_name(self):
        return self.get_full_name() or self.username

    @property
    def can_have_clients(self):
        """Solicitors and Consultants work with the clients assigned to them. Legal
        Assistants have no access to clients until the firm decides what they should do."""
        return self.is_firm_admin or self.role in (self.Role.SOLICITOR, self.Role.CONSULTANT)

    @property
    def masked_mobile(self):
        return f"number ending {self.mobile[-3:]}" if self.mobile else ""

    def clean(self):
        super().clean()
        if self.mobile:
            self.mobile = normalise_mobile(self.mobile)


class OneTimeCode(models.Model):
    """A six-digit code. Only an HMAC of it is stored, and it is tied to the
    browser session that asked for it, so a code read out to a caller is no use
    in the caller's browser."""

    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE)
    email = models.EmailField(blank=True)
    nonce = models.CharField(max_length=40)
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)

    @staticmethod
    def _digest(nonce, code):
        return hmac.new(settings.SECRET_KEY.encode(), f"{nonce}:{code}".encode(), hashlib.sha256).hexdigest()

    @classmethod
    def issue(cls, *, user=None, email=""):
        # A new code always retires the previous ones.
        previous = cls.objects.filter(used_at=None)
        previous = previous.filter(user=user) if user else previous.filter(user=None, email=email)
        previous.update(used_at=timezone.now())
        code = f"{secrets.randbelow(1_000_000):06d}"
        nonce = secrets.token_hex(16)
        row = cls.objects.create(
            user=user, email=email, nonce=nonce, digest=cls._digest(nonce, code),
            expires_at=timezone.now() + timedelta(minutes=settings.OTP_LIFETIME_MINUTES),
        )
        return row, code

    @classmethod
    def verify(cls, pk, code):
        """Returns the row when the code is right, otherwise None."""
        code = re.sub(r"\D", "", code or "")
        # Counting the attempt in SQL first means parallel guesses cannot share one attempt.
        claimed = cls.objects.filter(
            pk=pk, used_at=None, expires_at__gt=timezone.now(), attempts__lt=settings.OTP_MAX_ATTEMPTS
        ).update(attempts=models.F("attempts") + 1)
        if not claimed:
            return None
        row = cls.objects.get(pk=pk)
        if not hmac.compare_digest(row.digest, cls._digest(row.nonce, code)):
            return None
        won = cls.objects.filter(pk=pk, used_at=None).update(used_at=timezone.now())
        return row if won else None

    @classmethod
    def purge(cls):
        cls.objects.filter(expires_at__lt=timezone.now() - timedelta(days=1)).delete()
