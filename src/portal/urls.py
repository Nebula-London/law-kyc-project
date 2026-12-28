from django.urls import path

from . import views

app_name = "portal"
urlpatterns = [
    path("", views.home, name="home"),
    path("login/", views.login, name="login"),
    path("open/<str:token>/", views.open_link, name="open"),
    path("code/", views.code, name="code"),
    path("code/resend/", views.resend, name="resend"),
    path("logout/", views.logout, name="logout"),
    path("matters/<uuid:pk>/", views.matter_home, name="matter"),
    path("matters/<uuid:pk>/documents/", views.document_list, name="documents"),
    path("matters/<uuid:pk>/documents/<uuid:doc>/", views.document, name="document"),
    path("matters/<uuid:pk>/documents/<uuid:doc>/upload/", views.upload, name="upload"),
    path("matters/<uuid:pk>/documents/submit/", views.submit, name="submit"),
    path("matters/<uuid:pk>/documents/<uuid:doc>/save/", views.save_document, name="save_document"),
    path("matters/<uuid:pk>/documents/<uuid:doc>/files/<uuid:file>/remove/", views.remove_file, name="remove_file"),
    path("matters/<uuid:pk>/form/", views.form_home, name="form"),
    path("matters/<uuid:pk>/form/save/", views.form_save, name="form_save"),
    path("matters/<uuid:pk>/form/check/", views.form_check, name="form_check"),
    path("matters/<uuid:pk>/form/<slug:key>/", views.form_section, name="form_section"),
    path("matters/<uuid:pk>/letters/", views.letters, name="letters"),
    path("files/<uuid:pk>/", views.file, name="file"),
]
