import os

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from accounts.models import User, normalise_mobile


class Command(BaseCommand):
    help = "Creates the first administrator from ADMIN_ variables, if there are no staff accounts yet."

    def handle(self, *args, **options):
        if User.objects.exists():
            return
        username, password = os.environ.get("ADMIN_USERNAME", ""), os.environ.get("ADMIN_PASSWORD", "")
        if not username or not password:
            self.stdout.write("No staff accounts yet. Set ADMIN_USERNAME, ADMIN_PASSWORD, ADMIN_EMAIL and ADMIN_MOBILE.")
            return
        user = User(
            username=username, email=os.environ.get("ADMIN_EMAIL", ""), first_name=os.environ.get("ADMIN_FIRST_NAME", ""),
            last_name=os.environ.get("ADMIN_LAST_NAME", ""), role=User.Role.SOLICITOR, is_firm_admin=True,
        )
        try:
            mobile = os.environ.get("ADMIN_MOBILE", "")
            if mobile or settings.SMS_BACKEND == "twilio":
                user.mobile = normalise_mobile(mobile)
            validate_password(password, user)
            user.set_password(password)
            user.full_clean()
        except ValidationError as exc:
            raise CommandError("Could not create the administrator: " + " ".join(exc.messages)) from exc
        user.save()
        self.stdout.write(f"Administrator {username} created")
