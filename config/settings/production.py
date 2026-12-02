import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403

SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not SECRET_KEY:
    raise ImproperlyConfigured("SECRET_KEY must be set in production.")

ALLOWED_HOSTS = [
    host.strip() for host in os.environ.get("ALLOWED_HOSTS", "").split(",") if host.strip()
]
if not ALLOWED_HOSTS:
    raise ImproperlyConfigured("ALLOWED_HOSTS must be set in production.")

DEBUG = False
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = 31_536_000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]
# Render terminates TLS at its edge and forwards the original scheme.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Serve collected static assets with WhiteNoise in production.
MIDDLEWARE.insert(MIDDLEWARE.index("config.middleware.PreviewAccessMiddleware") + 1, "whitenoise.middleware.WhiteNoiseMiddleware")
STORAGES = {"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"}, "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"}}

# Old onrender.com address forwards to the main one.
CANONICAL_HOST = os.environ.get("CANONICAL_HOST", "").strip()
MIDDLEWARE.insert(MIDDLEWARE.index("django.middleware.security.SecurityMiddleware") + 1, "config.middleware.CanonicalHostMiddleware")

# Private uploads (SOP PDFs, task files) live on the service's disk when a folder is given.
if os.environ.get("PRIVATE_OPERATIONS_ROOT"):
    OPERATIONAL_DOCUMENT_ROOT = os.environ["PRIVATE_OPERATIONS_ROOT"]
    OPERATIONAL_DOCUMENT_STORAGE_DURABLE = True
    # Quiz pictures staff upload live on the same disk so they survive deploys.
    MEDIA_ROOT = os.environ.get("MEDIA_ROOT") or str(Path(os.environ["PRIVATE_OPERATIONS_ROOT"]).parent / "media")
