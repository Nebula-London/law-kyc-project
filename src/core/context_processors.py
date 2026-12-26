from django.conf import settings

from .models import FirmSettings


def site(request):
    return {
        "firm": FirmSettings.load(),
        "optional_modules": settings.OPTIONAL_MODULES,
        "is_demo": settings.APP_ENV == "demo",
        "max_upload_bytes": settings.MAX_UPLOAD_BYTES,
    }
