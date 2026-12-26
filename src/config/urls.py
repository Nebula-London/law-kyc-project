from django.urls import include, path

from core import views

urlpatterns = [
    path("", views.home),
    path("healthz", views.healthz),
    path("staff/", include("staff.urls")),
    path("portal/", include("portal.urls")),
]
handler404 = "core.views.not_found"
handler500 = "core.views.server_error"
