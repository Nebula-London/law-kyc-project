"""Settings, driven entirely by environment variables (see .env.example).

APP_ENV decides how strict start-up is. "demo" runs with throwaway secrets, a
fake inbox and a folder standing in for Dropbox. "production" refuses to start
unless real secrets and real delivery channels are configured.
"""
import os
from pathlib import Path
from urllib.parse import urlparse

from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=""):
    value = os.environ.get(name)
    return default if value is None or value == "" else value


def env_bool(name, default=False):
    return env(name, "1" if default else "0").strip().lower() in {"1", "true", "yes", "on"}


def env_int(name, default):
    try:
        return int(env(name, str(default)))
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name} must be a whole number") from exc


def env_list(name, default=""):
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


APP_ENV = env("APP_ENV", "demo")
if APP_ENV not in {"demo", "production", "test"}:
    raise ImproperlyConfigured("APP_ENV must be demo, production or test")
IS_PRODUCTION = APP_ENV == "production"
DEBUG = env_bool("DEBUG", False)

SECRET_KEY = env("SECRET_KEY", "demo-insecure-secret-key-do-not-use-in-production")
# First key encrypts; every key listed can decrypt, so keys can be rotated.
FIELD_ENCRYPTION_KEYS = env_list("FIELD_ENCRYPTION_KEYS", "demo-insecure-encryption-key-do-not-use")

SITE_URL = env("SITE_URL", "http://localhost:8080").rstrip("/")
_site = urlparse(SITE_URL)
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS") or (
    [_site.hostname] if IS_PRODUCTION else ["*"]
)
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS") or [SITE_URL]
USE_HTTPS = _site.scheme == "https"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "core",
    "accounts",
    "clients",
    "documents",
    "notifications",
    "intake",
    "practice",
    "cloud",
    "staff",
    "portal",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "core.middleware.ClientAddressMiddleware",
    "core.middleware.RealmSessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.SecurityHeadersMiddleware",
    "core.middleware.SessionLimitMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.site",
            ]
        },
    }
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("POSTGRES_DB", "examplelegal"),
        "USER": env("POSTGRES_USER", "examplelegal"),
        "PASSWORD": env("POSTGRES_PASSWORD", "demo-insecure-db-password"),
        "HOST": env("POSTGRES_HOST", "db"),
        "PORT": env("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REDIS_URL = env("REDIS_URL", "redis://redis:6379/0")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
        "KEY_PREFIX": "clp",
    }
}

# --- Authentication -------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "staff:login"
LOGIN_REDIRECT_URL = "staff:dashboard"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24 * 3

OTP_LIFETIME_MINUTES = env_int("OTP_LIFETIME_MINUTES", 10)
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_SECONDS = env_int("OTP_RESEND_SECONDS", 45)
OTP_MAX_PER_HOUR = env_int("OTP_MAX_PER_HOUR", 8)
# Temporary diagnostic: also write generated sign-in codes to the console logs.
ECHO_OTP = env_bool("ECHO_OTP", False)
MAGIC_LINK_DAYS = env_int("MAGIC_LINK_DAYS", 60)

# --- Sessions and cookies -------------------------------------------------
# Staff and clients get separate cookies, each limited to its own path, so a
# client session is never even sent to a staff URL (core.middleware).
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = USE_HTTPS
STAFF_IDLE_MINUTES = env_int("STAFF_IDLE_MINUTES", 60)
STAFF_MAX_HOURS = env_int("STAFF_MAX_HOURS", 12)
CLIENT_IDLE_MINUTES = env_int("CLIENT_IDLE_MINUTES", 60)
CLIENT_MAX_HOURS = env_int("CLIENT_MAX_HOURS", 12)
CSRF_USE_SESSIONS = True
CSRF_FAILURE_VIEW = "core.views.csrf_failure"
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_HSTS_SECONDS = 31536000 if USE_HTTPS and IS_PRODUCTION else 0
X_FRAME_OPTIONS = "DENY"

# --- Locale ---------------------------------------------------------------
LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Europe/London"
USE_TZ = True
USE_I18N = False
DATE_FORMAT = "j M Y"

# --- Files ----------------------------------------------------------------
STATIC_URL = "/static/"
STATIC_ROOT = env("STATIC_ROOT", str(BASE_DIR / "staticfiles"))
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if APP_ENV == "test"
        else "core.staticfiles.HashedStaticFilesStorage"
    },
}
WHITENOISE_MIMETYPES = {".mjs": "text/javascript", ".wasm": "application/wasm"}

DATA_DIR = Path(env("DATA_DIR", str(BASE_DIR.parent / "data")))
# "Strictly under 5 MB": 5,000,000 bytes satisfies both readings of a megabyte.
MAX_UPLOAD_BYTES = 5_000_000
MAX_FILES_PER_SUBMISSION = env_int("MAX_FILES_PER_SUBMISSION", 30)
MAX_PDF_PAGES = env_int("MAX_PDF_PAGES", 300)
LOCAL_COPY_DAYS = env_int("LOCAL_COPY_DAYS", 30)
# Files a client saved but never submitted are kept while the case is open, then this long after it closes.
STAGED_UPLOAD_DAYS = env_int("STAGED_UPLOAD_DAYS", 14)
# Uploads are held in memory only: identity documents never reach /tmp unencrypted.
FILE_UPLOAD_HANDLERS = ["core.uploads.BoundedMemoryUploadHandler"]
FILE_UPLOAD_MAX_MEMORY_SIZE = MAX_UPLOAD_BYTES
DATA_UPLOAD_MAX_MEMORY_SIZE = 2_500_000
DATA_UPLOAD_MAX_NUMBER_FIELDS = 3000

CLAMAV_HOST = env("CLAMAV_HOST")
CLAMAV_PORT = env_int("CLAMAV_PORT", 3310)

# --- Dropbox --------------------------------------------------------------
CLOUD_BACKEND = env("CLOUD_BACKEND", "dropbox" if IS_PRODUCTION else "local")
DROPBOX_APP_KEY = env("DROPBOX_APP_KEY")
DROPBOX_APP_SECRET = env("DROPBOX_APP_SECRET")
DROPBOX_REFRESH_TOKEN = env("DROPBOX_REFRESH_TOKEN")

# --- Email and SMS --------------------------------------------------------
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST", "mailpit")
EMAIL_PORT = env_int("EMAIL_PORT", 1025)
EMAIL_HOST_USER = env("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", False)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "Example Legal Services <no-reply@examplelegal.example>")
SMS_BACKEND = env("SMS_BACKEND", "email")  # twilio | none (email code) | email (demo inbox)
TWILIO_ACCOUNT_SID = env("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = env("TWILIO_AUTH_TOKEN")
TWILIO_FROM = env("TWILIO_FROM")

# --- Module 4: inbound mailbox (optional) ---------------------------------
IMAP_HOST = env("IMAP_HOST")
IMAP_PORT = env_int("IMAP_PORT", 993)
IMAP_USER = env("IMAP_USER")
IMAP_PASSWORD = env("IMAP_PASSWORD")
IMAP_USE_SSL = env_bool("IMAP_USE_SSL", True)
IMAP_FOLDER = env("IMAP_FOLDER", "INBOX")

# Modules 1 and 2 are the current scope and always on. 3, 4 and 5 are flags.
OPTIONAL_MODULES = {int(m) for m in env_list("OPTIONAL_MODULES", "" if IS_PRODUCTION else "3,4,5")}

# --- Background work ------------------------------------------------------
CELERY_BROKER_URL = REDIS_URL
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_TIME_LIMIT = 300
CELERY_TIMEZONE = TIME_ZONE
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BEAT_SCHEDULE_FILENAME = env("CELERY_BEAT_FILE", "/tmp/celerybeat-schedule")
CELERY_BEAT_SCHEDULE = {
    "send-due-notices": {"task": "notifications.tasks.send_due_notices", "schedule": 60.0},
    "retry-queued-emails": {"task": "notifications.tasks.retry_queued_emails", "schedule": 120.0},
    "sync-pending-files": {"task": "cloud.tasks.sync_pending", "schedule": 120.0},
    "case-archives": {"task": "documents.tasks.process_archives", "schedule": 120.0},
    "client-reminders": {"task": "clients.tasks.send_due_reminders", "schedule": crontab(minute="*/10")},
    "build-missing-dockets": {"task": "intake.tasks.build_missing_dockets", "schedule": 300.0},
    "housekeeping": {"task": "core.tasks.housekeeping", "schedule": crontab(hour=3, minute=20)},
    "deadline-alerts": {"task": "practice.tasks.send_deadline_alerts", "schedule": crontab(minute=5)},
    "file-reviews": {"task": "practice.tasks.schedule_file_reviews", "schedule": crontab(hour=6, minute=30)},
    "poll-inbox": {"task": "practice.tasks.poll_inbox", "schedule": 180.0},
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    # fontTools logs every glyph table at INFO when WeasyPrint subsets fonts.
    "loggers": {"fontTools": {"level": "WARNING"}, "weasyprint": {"level": "ERROR"}},
}

if APP_ENV == "test":
    CELERY_TASK_ALWAYS_EAGER = True
    CELERY_TASK_EAGER_PROPAGATES = True
    EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

if IS_PRODUCTION:
    problems = []
    if SECRET_KEY.startswith("demo-insecure") or len(SECRET_KEY) < 40:
        problems.append("SECRET_KEY must be a random value of at least 40 characters")
    if any(k.startswith("demo-insecure") or len(k) < 32 for k in FIELD_ENCRYPTION_KEYS):
        problems.append("FIELD_ENCRYPTION_KEYS must be random values of at least 32 characters")
    if DATABASES["default"]["PASSWORD"].startswith("demo-insecure"):
        problems.append("POSTGRES_PASSWORD must be set")
    if not USE_HTTPS:
        problems.append("SITE_URL must start with https://")
    if DEBUG:
        problems.append("DEBUG must be off")
    if SMS_BACKEND not in {"twilio", "none"}:
        problems.append("SMS_BACKEND must be twilio or none (email is demo-only)")
    elif SMS_BACKEND == "twilio" and not (TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_FROM):
        problems.append("TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and TWILIO_FROM are required when SMS_BACKEND=twilio")
    if EMAIL_HOST == "mailpit":
        problems.append("EMAIL_HOST must point at a real mail server")
    if CLOUD_BACKEND not in {"dropbox", "local"}:
        problems.append("CLOUD_BACKEND must be dropbox or local")
    elif CLOUD_BACKEND == "dropbox" and not (DROPBOX_APP_KEY and DROPBOX_APP_SECRET):
        problems.append("DROPBOX_APP_KEY and DROPBOX_APP_SECRET are required when CLOUD_BACKEND=dropbox")
    if problems:
        raise ImproperlyConfigured("Refusing to start in production:\n - " + "\n - ".join(problems))
