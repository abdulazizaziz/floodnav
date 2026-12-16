import os
os.environ.setdefault("SECRET_KEY", "test-only-key-with-at-least-thirty-two-characters")
from .settings import *  # noqa: F403
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
SECRET_KEY = "test-only-key-with-at-least-thirty-two-characters"
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
STATICFILES_DIRS = []
REST_FRAMEWORK = {**REST_FRAMEWORK, "DEFAULT_THROTTLE_CLASSES": []}

# Use threads for routine tests; a dedicated test exercises real spawned processes.
ROUTING_EXECUTOR = 'thread'
