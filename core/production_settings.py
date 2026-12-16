"""Northflank/container settings; local runserver continues to use core.settings."""
import os

# Set before importing settings so MySQL options are constructed with TLS enabled.
os.environ.setdefault("DB_SSL_MODE", "VERIFY_IDENTITY")
from .settings import *  # noqa: F403, E402

DEBUG = False
INSTALLED_APPS = [app for app in INSTALLED_APPS if app != "debug_toolbar"]
MIDDLEWARE = [item for item in MIDDLEWARE if not item.startswith("debug_toolbar.")]
MIDDLEWARE.insert(
    MIDDLEWARE.index("django.middleware.security.SecurityMiddleware") + 1,
    "whitenoise.middleware.WhiteNoiseMiddleware",
)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
WHITENOISE_KEEP_ONLY_HASHED_FILES = True

# Northflank terminates HTTPS and supplies X-Forwarded-Proto.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = os.getenv("SECURE_SSL_REDIRECT", "True").lower() == "true"
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# Avoid additional Python processes and retained graph snapshots on the 256 MB tier.
ROUTING_EXECUTOR = os.getenv("ROUTING_EXECUTOR", "thread")
ROUTING_PARALLEL_WORKERS = int(os.getenv("ROUTING_PARALLEL_WORKERS", "1"))
ROUTING_BATCH_MAX = int(os.getenv("ROUTING_BATCH_MAX", "2"))
ROUTING_GRAPH_TTL = int(os.getenv("ROUTING_GRAPH_TTL", "0"))
if not os.getenv("CACHE_LOCATION"):
    CACHES = {"default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "OPTIONS": {"MAX_ENTRIES": 64},
    }}
