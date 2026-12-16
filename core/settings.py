import os
from pathlib import Path

from dotenv import load_dotenv
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")
SECRET_KEY = os.environ["SECRET_KEY"]

DEBUG = os.getenv("DEBUG", "False").lower() == "true"

ALLOWED_HOSTS = [host.strip() for host in os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1,[::1]').split(',') if host.strip()]

INSTALLED_APPS = [
    "accounts.admin_apps.AccountAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "djoser",
    "debug_toolbar",

    "api",
    "accounts",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "core.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "core.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.getenv("DB_NAME"),
        "USER": os.getenv("DB_USER"),
        "PASSWORD": os.getenv("DB_PASSWORD"),
        "HOST": os.getenv("DB_HOST", "localhost"),
        "PORT": os.getenv("DB_PORT", "3306"),
    }
}

# Leave TLS options unset for local MySQL. Production requires verified TLS.
db_ssl_mode = os.getenv("DB_SSL_MODE", "").upper()
if db_ssl_mode:
    if db_ssl_mode not in {"DISABLED", "REQUIRED", "VERIFY_CA", "VERIFY_IDENTITY"}:
        raise ImproperlyConfigured("Invalid DB_SSL_MODE")
    DATABASES["default"]["OPTIONS"] = {"ssl_mode": db_ssl_mode}
    if db_ssl_mode in {"VERIFY_CA", "VERIFY_IDENTITY"}:
        ca_path = os.getenv("DB_SSL_CA", "/etc/ssl/certs/ca-certificates.crt")
        if not Path(ca_path).is_file():
            raise ImproperlyConfigured("DB_SSL_CA must point to a readable CA certificate file")
        DATABASES["default"]["OPTIONS"]["ssl"] = {"ca": ca_path}
DATABASES["default"]["CONN_MAX_AGE"] = int(os.getenv("DB_CONN_MAX_AGE", "0"))
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
DATABASES["default"].setdefault("OPTIONS", {})["connect_timeout"] = int(os.getenv("DB_CONNECT_TIMEOUT", "10"))

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "accounts.authentication.SessionJWTAuthentication",
    ),
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True


STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"] if (BASE_DIR / "static").exists() else []


MEDIA_URL = "/media/"
MEDIA_ROOT = os.path.join(BASE_DIR, "media")

# Accounts security configuration. Djoser remains responsible for user lifecycle.
from datetime import timedelta
REST_FRAMEWORK.update({
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_CLASSES": ["accounts.throttles.AuthenticationThrottle"],
    "DEFAULT_THROTTLE_RATES": {"authentication": "10/min", "password_reset": "5/hour"},
    "DEFAULT_PAGINATION_CLASS": "accounts.pagination.StandardPagination",
    "PAGE_SIZE": 50,
    "EXCEPTION_HANDLER": "accounts.exceptions.exception_handler",
})
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "CHECK_REVOKE_TOKEN": True,
    "TOKEN_OBTAIN_SERIALIZER": "accounts.serializers.LoginSerializer",
    "TOKEN_REFRESH_SERIALIZER": "accounts.serializers.RefreshSerializer",
}
DJOSER = {
    "TOKEN_MODEL": None,
    "HIDE_USERS": True,
    "SEND_ACTIVATION_EMAIL": os.getenv("SEND_ACTIVATION_EMAIL", "False").lower() == "true",
    "ACTIVATION_URL": "activate/{uid}/{token}",
    "PASSWORD_RESET_CONFIRM_URL": "reset-password/{uid}/{token}",
    "EMAIL_FRONTEND_DOMAIN": os.getenv("FRONTEND_DOMAIN", "localhost:3000"),
    "EMAIL_FRONTEND_PROTOCOL": os.getenv("FRONTEND_PROTOCOL", "http"),
    "SERIALIZERS": {
        "user_create": "accounts.serializers.SafeRegistrationSerializer",
        "user": "accounts.serializers.SafeUserSerializer",
        "current_user": "accounts.serializers.SafeUserSerializer",
    },
    "PERMISSIONS": {
        "user": ["accounts.permissions.DjoserUserPermission"],
        "user_list": ["accounts.permissions.DjoserUserPermission"],
        "user_delete": ["accounts.permissions.DjoserUserPermission"],
    },
}
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True").lower() == "true"
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "noreply@localhost")

if DEBUG:
    MIDDLEWARE.insert(0, "debug_toolbar.middleware.DebugToolbarMiddleware")
else:
    INSTALLED_APPS.remove("debug_toolbar")

# A shared cache is required for consistent throttling across production workers.
if os.getenv("CACHE_LOCATION"):
    CACHES = {"default": {
        "BACKEND": os.getenv("CACHE_BACKEND", "django.core.cache.backends.redis.RedisCache"),
        "LOCATION": os.environ["CACHE_LOCATION"],
    }}


# Geography, roads and navigation configuration.
INSTALLED_APPS += ['drf_spectacular', 'geography', 'roads', 'navigation']
MIDDLEWARE.insert(MIDDLEWARE.index('django.middleware.common.CommonMiddleware'), 'corsheaders.middleware.CorsMiddleware')
CORS_ALLOWED_ORIGINS = [origin.strip() for origin in os.getenv('CORS_ALLOWED_ORIGINS', '').split(',') if origin.strip()]
CSRF_TRUSTED_ORIGINS = [origin.strip() for origin in os.getenv('CSRF_TRUSTED_ORIGINS', '').split(',') if origin.strip()]
REST_FRAMEWORK['DEFAULT_SCHEMA_CLASS'] = 'drf_spectacular.openapi.AutoSchema'
REST_FRAMEWORK['DEFAULT_THROTTLE_RATES'].update({'navigation': '30/min', 'navigation_batch': '5/min', 'osm_import': '5/hour'})
SPECTACULAR_SETTINGS = {
    'TITLE': 'FloodNav API', 'VERSION': '1.0.0', 'COMPONENT_SPLIT_REQUEST': True,
    'DESCRIPTION': 'Session JWT authentication, module RBAC, geography, directed roads and emergency navigation. '
                   'OSM data © OpenStreetMap contributors, ODbL: https://www.openstreetmap.org/copyright',
    'SERVE_PERMISSIONS': ['accounts.permissions.StaffAdministrativeAccountPermission'],
    'SERVE_AUTHENTICATION': ['rest_framework.authentication.SessionAuthentication', 'accounts.authentication.SessionJWTAuthentication'],
}
FLOODNAV_PERMISSION_MODULES = {
    'geography': {'label': 'Geography', 'actions': {'import_data': 'Import boundaries', 'activate': 'Activate', 'deactivate': 'Deactivate'}},
    'navigation': {'label': 'Navigation', 'actions': {'test_routes': 'Test routes', 'compare': 'Compare algorithms'}},
}
OSM_USER_AGENT = os.getenv('OSM_USER_AGENT', '')
OSM_NOMINATIM_URL = os.getenv('OSM_NOMINATIM_URL', 'https://nominatim.openstreetmap.org/')
OSM_OVERPASS_URL = os.getenv('OSM_OVERPASS_URL', 'https://overpass-api.de/api')
OSM_REQUEST_TIMEOUT = int(os.getenv('OSM_REQUEST_TIMEOUT', '120'))
ROAD_DEFAULT_SPEED_KPH = float(os.getenv('ROAD_DEFAULT_SPEED_KPH', '30'))
ROAD_IMPORT_MAX_EDGES = int(os.getenv('ROAD_IMPORT_MAX_EDGES', '200000'))
ROUTING_GRAPH_TTL = int(os.getenv('ROUTING_GRAPH_TTL', '300'))
ROUTING_HAZARD_THRESHOLD = float(os.getenv('ROUTING_HAZARD_THRESHOLD', '0.7'))
ROUTING_RISK_FACTOR = float(os.getenv('ROUTING_RISK_FACTOR', '10'))
ROUTING_MAX_SNAP_METERS = float(os.getenv('ROUTING_MAX_SNAP_METERS', '2000'))
ROUTING_MAX_SECONDS = float(os.getenv('ROUTING_MAX_SECONDS', '10'))
ROUTING_MAX_EXPANSIONS = int(os.getenv('ROUTING_MAX_EXPANSIONS', '500000'))
ROUTING_PARALLEL_WORKERS = int(os.getenv('ROUTING_PARALLEL_WORKERS', '4'))
ROUTING_BATCH_MAX = int(os.getenv('ROUTING_BATCH_MAX', '8'))

ROUTING_EXECUTOR = os.getenv('ROUTING_EXECUTOR', 'process')

EMAIL_USE_SSL = os.getenv('EMAIL_USE_SSL', 'False').lower() == 'true'
SESSION_COOKIE_SECURE = os.getenv('SESSION_COOKIE_SECURE', str(not DEBUG)).lower() == 'true'
CSRF_COOKIE_SECURE = os.getenv('CSRF_COOKIE_SECURE', str(not DEBUG)).lower() == 'true'
SECURE_SSL_REDIRECT = os.getenv('SECURE_SSL_REDIRECT', 'False').lower() == 'true'
SESSION_COOKIE_HTTPONLY = True
