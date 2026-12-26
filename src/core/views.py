from django.db import connection
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render


def home(request):
    return redirect("portal:login")


def healthz(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return HttpResponse("ok", content_type="text/plain")


def csrf_failure(request, reason=""):
    if request.headers.get("X-Requested-With") == "fetch":
        return JsonResponse({"error": "signed_out"}, status=401)
    return render(request, "errors/expired.html", status=403)


def not_found(request, exception=None):
    return render(request, "errors/404.html", status=404)


def server_error(request):
    return HttpResponse(
        "<!doctype html><title>Something went wrong</title>"
        "<p>Something went wrong on our side. Your saved information is safe. Please try again in a minute.</p>",
        status=500,
    )
