import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[2]

SECRET_KEY = os.environ.get("SECRET_KEY", "")
DEBUG = False

# Build 18A is activated only on the existing, approved Preview service.
# Tests/local review opt in explicitly through their isolated settings.
BTW_TASK_REMINDERS_ENABLED = (
    os.environ.get('RENDER_SERVICE_ID') == 'srv-db8n044s728c73aaet00'
    and os.environ.get('BTW_PREVIEW_GATE_ENABLED', '').lower() == 'true'
    and os.environ.get('EMAIL_BACKEND') == 'django.core.mail.backends.locmem.EmailBackend'
)
# Production can run the same reminders. Nothing is delivered on any copy of the app until an
# administrator presses "Turn on reminders" in Settings → Reminders (BTW_REMINDERS_MASTER_SWITCH).
BTW_PRODUCTION_SERVICE = 'srv-dbuaufff3r2c73diht3g'
BTW_TASK_REMINDERS_ENABLED = BTW_TASK_REMINDERS_ENABLED or os.environ.get('RENDER_SERVICE_ID') == BTW_PRODUCTION_SERVICE
BTW_EVENT_APPROVAL_REMINDERS_ENABLED = BTW_TASK_REMINDERS_ENABLED
BTW_REMINDERS_MASTER_SWITCH = True
ALLOWED_HOSTS = [
    host.strip() for host in os.environ.get("ALLOWED_HOSTS", "").split(",") if host.strip()
]

INSTALLED_APPS = [
    "apps.crm.apps.CrmConfig",
    "apps.recruiting.apps.RecruitingConfig",
    "apps.trailer_control.apps.TrailerControlConfig",
    "apps.stations.apps.StationsConfig",
    "apps.assessments.apps.AssessmentsConfig",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.core.apps.CoreConfig",
    "apps.accounts.apps.AccountsConfig",
    "apps.customers.apps.CustomersConfig",
    "apps.staffing.apps.StaffingConfig",
    "apps.operations.apps.OperationsConfig",
    "apps.workdays.apps.WorkdaysConfig",
    "apps.event_reports.apps.EventReportsConfig",
    "apps.reporting.apps.ReportingConfig",
    'apps.participants.apps.ParticipantsConfig',
    'apps.events.apps.EventsConfig',
    "apps.games.apps.GamesConfig",
    "apps.simulators.apps.SimulatorsConfig",
    "apps.sops.apps.SopsConfig",
    "apps.messaging.apps.MessagingConfig",
    "apps.reminders.apps.RemindersConfig",
    "apps.training.apps.TrainingConfig",
    "apps.insights.apps.InsightsConfig",
    "django.contrib.humanize",
    "apps.billing.apps.BillingConfig",
    "apps.onboarding.apps.OnboardingConfig",
    "apps.security.apps.SecurityConfig",
    "apps.backups.apps.BackupsConfig",
]

MIDDLEWARE = [
    "config.middleware.EmbeddableSignupMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "config.middleware.PreviewAccessMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.accounts.staff_preview.StaffPreviewMiddleware",
    "apps.accounts.middleware.StaffAdministrationBoundary",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.security.middleware.TwoStepMiddleware",
    "apps.reporting.usage.UsageMiddleware",
    "apps.participants.assignment_access.AssignmentScopeMiddleware",
]

ROOT_URLCONF = "config.urls"

# The public sign-up pages may be embedded on these websites (the Built to Work WordPress site).
SIGNUP_EMBED_ORIGINS = tuple(o.strip() for o in os.environ.get(
    "SIGNUP_EMBED_ORIGINS", "https://builttoworkusa.com,https://www.builttoworkusa.com").split(",") if o.strip())

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
"apps.internal_ui.context_processors.workspace_navigation",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
DATABASE_ENGINE = os.environ.get("DB_ENGINE", "sqlite").lower()
if DATABASE_URL:
    import dj_database_url

    DATABASES = {"default": dj_database_url.parse(DATABASE_URL, conn_max_age=600, ssl_require=True)}
elif DATABASE_ENGINE == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get("DB_NAME", str(BASE_DIR / "db.sqlite3")),
        }
    }
elif DATABASE_ENGINE in {"postgres", "postgresql"}:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("DB_NAME", ""),
            "USER": os.environ.get("DB_USER", ""),
            "PASSWORD": os.environ.get("DB_PASSWORD", ""),
            "HOST": os.environ.get("DB_HOST", "localhost"),
            "PORT": os.environ.get("DB_PORT", "5432"),
        }
    }
else:
    raise ValueError("DB_ENGINE must be 'sqlite' or 'postgresql'.")

TEST_RUNNER = "apps.core.test_runner.ProjectTestRunner"
# Backups write times with every digit (apps/backups/serializer.py).
SERIALIZATION_MODULES = {"btwjsonl": "apps.backups.serializer"}

AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/New_York"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = Path(os.environ.get("STATIC_ROOT", BASE_DIR / "staticfiles"))
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
PRIVATE_CONSENT_ROOT = Path(os.environ.get("PRIVATE_CONSENT_ROOT", BASE_DIR / "private_consent_documents"))
PRIVATE_DOCUMENT_ROOT = Path(os.environ.get("PRIVATE_DOCUMENT_ROOT", BASE_DIR / "private_media" / "participant_documents"))
BTW_PREVIEW_GATE_ENABLED = os.environ.get("BTW_PREVIEW_GATE_ENABLED", "false").lower() == "true"
# Portal views (participant and customer, with practice data) on every site, not just the preview site.
BTW_PORTAL_VIEWS_ENABLED = os.environ.get("BTW_PORTAL_VIEWS_ENABLED", "true").lower() == "true"
BTW_PREVIEW_GATE_USERNAME = os.environ.get("BTW_PREVIEW_GATE_USERNAME", "")
BTW_PREVIEW_GATE_PASSWORD = os.environ.get("BTW_PREVIEW_GATE_PASSWORD", "")
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTHENTICATION_BACKENDS = [
    "apps.customers.auth.CustomerAuthenticationBackend",
    "apps.participants.auth.ParticipantAuthenticationBackend",
    "django.contrib.auth.backends.ModelBackend",
    "apps.participants.assignment_access.AssignedPeopleBackend",
]

# The local capture API is disabled until a private LAN helper token is configured.
SIMULATOR_INGESTION_TOKEN = os.environ.get("SIMULATOR_INGESTION_TOKEN", "")
SIMULATOR_TEST_IDENTIFIER = os.environ.get("SIMULATOR_TEST_IDENTIFIER", "0000000000")

# Trailer communications use deployment-provided providers. No real sends occur
# until the sender and transport settings are configured.
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
PARTICIPANT_PORTAL_BASE_URL = os.environ.get('PARTICIPANT_PORTAL_BASE_URL', os.environ.get('RENDER_EXTERNAL_URL', ''))
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "25"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "false").lower() == "true"
# Generic sender for automatic email, e.g. "Built to Work <noreply@example.com>".
# Messages people may answer can carry BTW_EMAIL_REPLY_TO (a watched inbox).
BTW_EMAIL_FROM = os.environ.get("BTW_EMAIL_FROM", "")
BTW_EMAIL_REPLY_TO = [a.strip() for a in os.environ.get("BTW_EMAIL_REPLY_TO", "").split(",") if a.strip()]
if BTW_EMAIL_FROM:
    DEFAULT_FROM_EMAIL = BTW_EMAIL_FROM
    SERVER_EMAIL = BTW_EMAIL_FROM
BTW_TICKET_EMAIL_FROM = os.environ.get("BTW_TICKET_EMAIL_FROM", "") or BTW_EMAIL_FROM
# Texting: EZ Texting signs in with a dedicated teammate login (never a personal one).
BTW_SMS_PROVIDER = os.environ.get("BTW_SMS_PROVIDER", "")
EZTEXTING_USERNAME = os.environ.get("EZTEXTING_USERNAME", "")
EZTEXTING_PASSWORD = os.environ.get("EZTEXTING_PASSWORD", "")
BTW_SMS_PROVIDER_URL = os.environ.get("BTW_SMS_PROVIDER_URL", "")
# "Connect your Gmail": an Internal OAuth client in the company's Google Cloud project.
GOOGLE_OAUTH_CLIENT_ID = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "")
GOOGLE_OAUTH_CLIENT_SECRET = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "")
GOOGLE_OAUTH_ALLOWED_DOMAIN = os.environ.get("GOOGLE_OAUTH_ALLOWED_DOMAIN", "").strip().lower()
BTW_SMS_PROVIDER_TOKEN = os.environ.get("BTW_SMS_PROVIDER_TOKEN", "")
BTW_CENTRAL_SYNC_URL = os.environ.get("BTW_CENTRAL_SYNC_URL", "")

PRIVATE_HISTORICAL_ROOT = Path(os.environ.get("PRIVATE_HISTORICAL_ROOT", BASE_DIR / "private_historical_imports"))
PRIVATE_ONBOARDING_ROOT = Path(os.environ.get("PRIVATE_ONBOARDING_ROOT", BASE_DIR / "private_customer_onboarding"))

# Opt-in trailer-local operations. Disabled on existing deployments by default.
TRAILER_CONTROL_ENABLED = os.environ.get("TRAILER_CONTROL_ENABLED", "false").lower() == "true"
TRAILER_CONTROL_IDENTITY = os.environ.get("BTW_TRAILER_IDENTITY", "").strip()
TRAILER_CONTROL_DATA_ROOT = os.environ.get("TRAILER_CONTROL_DATA_ROOT", "")
TRAILER_CONTROL_VIDEO_ROOT = os.environ.get("TRAILER_CONTROL_VIDEO_ROOT", "")


# Email administrators about app errors (Settings → Security can turn this off).
BTW_ERROR_ALERTS = os.environ.get("BTW_ERROR_ALERTS", "true").lower() != "false"
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {"class": "logging.StreamHandler"},
        "admin_alert": {"level": "ERROR", "class": "apps.security.alerts.AdminAlertHandler"},
    },
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "django.request": {"handlers": ["console", "admin_alert"], "level": "ERROR", "propagate": False},
        "apps": {"handlers": ["console", "admin_alert"], "level": "WARNING", "propagate": False},
    },
}
