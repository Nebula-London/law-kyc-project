from celery import shared_task
from django.core.management import call_command


@shared_task
def housekeeping():
    """Nightly: expired sessions and codes, abandoned uploads, old local copies."""
    from accounts.models import OneTimeCode
    from documents.archive import clear_abandoned_workspaces
    from documents.services import purge_local_copies, purge_stale_staged

    call_command("clearsessions")
    OneTimeCode.purge()
    purge_stale_staged()
    purge_local_copies()
    clear_abandoned_workspaces()
