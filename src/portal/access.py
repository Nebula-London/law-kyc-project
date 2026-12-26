from functools import wraps

from django.http import Http404, JsonResponse
from django.shortcuts import redirect

from clients.models import Matter


def client_required(view):
    """Sets request.portal_email. Views must fetch everything through own_matter()."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        email = request.session.get("portal_email")
        if not email:
            if request.headers.get("X-Requested-With") == "fetch":
                return JsonResponse({"error": "signed_out"}, status=401)
            return redirect("portal:login")
        request.portal_email = email
        return view(request, *args, **kwargs)

    return wrapped


def own_matters(request):
    return Matter.objects.visible_to_clients().filter(client__email__iexact=request.portal_email).select_related(
        "client", "responsible", "questionnaire__route")


def own_matter(request, pk):
    matter = own_matters(request).filter(pk=pk).first()
    if matter is None:
        raise Http404
    return matter
