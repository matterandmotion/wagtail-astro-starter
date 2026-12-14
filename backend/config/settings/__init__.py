"""Select the settings module from WORK_ENV (local, test or production)."""

import os

from django.core.exceptions import ImproperlyConfigured

WORK_ENV = os.environ.get("WORK_ENV", "local").strip() or "local"

if WORK_ENV == "local":
    from .local import *  # noqa: F403
elif WORK_ENV == "test":
    from .test import *  # noqa: F403
elif WORK_ENV == "production":
    from .production import *  # noqa: F403
else:
    raise ImproperlyConfigured(f"Unknown WORK_ENV {WORK_ENV!r}; use local, test or production.")
