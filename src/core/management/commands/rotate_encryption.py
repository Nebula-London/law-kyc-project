from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from core.crypto import EncryptedTextField, fernet


class Command(BaseCommand):
    help = "Re-encrypts every stored value and file with the first key in FIELD_ENCRYPTION_KEYS."

    def handle(self, *args, **options):
        total = 0
        for model in apps.get_models():
            names = [f.attname for f in model._meta.concrete_fields if isinstance(f, EncryptedTextField)]
            if not names:
                continue
            for pk in list(model.objects.values_list("pk", flat=True)):
                with transaction.atomic():
                    row = model.objects.select_for_update().filter(pk=pk).first()
                    if row:
                        # A bulk update leaves auto_now timestamps alone.
                        model.objects.filter(pk=pk).update(**{n: getattr(row, n) for n in names})
                        total += 1
        files = 0
        for path in (settings.DATA_DIR / "files").glob("*.enc"):
            temporary = path.with_suffix(".tmp")
            temporary.write_bytes(fernet().rotate(path.read_bytes()))
            temporary.replace(path)
            files += 1
        self.stdout.write(f"Re-encrypted {total} rows and {files} files. The old key can now be removed.")
