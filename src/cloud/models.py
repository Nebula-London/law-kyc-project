from django.conf import settings
from django.db import models

from core.crypto import EncryptedTextField


class DropboxConnection(models.Model):
    """The firm's Dropbox account, linked by an administrator through OAuth."""

    refresh_token = EncryptedTextField()
    account_name = models.CharField(max_length=200)
    account_email = models.EmailField(blank=True)
    root_namespace = models.CharField(max_length=60, blank=True)
    connected_at = models.DateTimeField(auto_now=True)
    connected_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def current(cls):
        return cls.objects.filter(pk=1).first()
