from .models import AuditEvent


def record(action, summary, *, request=None, matter=None, user=None, client=None, **data):
    """Write one audit row. Never pass passwords, codes or answer contents."""
    ip = getattr(request, "client_ip", None)
    if user is None and request is not None and client is None:
        candidate = getattr(request, "user", None)
        if candidate is not None and candidate.is_authenticated:
            user = candidate
        elif getattr(request, "portal_email", None):
            client = request.portal_email
    if user is not None:
        kind, actor = "staff", user.display_name
    elif client:
        kind, actor = "client", str(client)
    else:
        kind, actor = "system", "System"
    return AuditEvent.objects.create(
        actor_kind=kind, actor=actor[:200], user=user, matter=matter,
        action=action, summary=summary[:500], data=data, ip=ip,
    )
