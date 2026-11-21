from .test_settings import *  # noqa: F403
from .settings import DATABASES
# Separate Django-managed test database; never reuse the application database.
DATABASES = {"default": {**DATABASES["default"], "TEST": {"NAME": "test_floodnav_accounts"}}}
