"""Django settings for the throwaway backend that the e2e suite and the benchmark run.

The project's local settings (what WORK_ENV=local selects), with the database
and media files in a temporary directory so a developer's db.sqlite3 and
media/ are never touched. Everything else comes from the environment, as in
any deployment (HEADLESS_BUILD_TOKEN, FRONTEND_URL, CLOUDFLARE_DEPLOY_HOOK_URL…).
"""

import os

from config.settings.local import *  # noqa: F403
from config.settings.local import WAGTAIL_HEADLESS_SEO

_work_dir = os.environ["E2E_WORK_DIR"]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.path.join(_work_dir, "db.sqlite3"),
        "OPTIONS": {
            # The server and the scripts that change content share the file:
            # wait for locks instead of failing, and let readers run during writes.
            "timeout": 30,
            "transaction_mode": "IMMEDIATE",
            "init_command": "PRAGMA journal_mode=WAL;",
        },
    }
}
MEDIA_ROOT = os.path.join(_work_dir, "media")

# The benchmark measures without DEBUG, which keeps every SQL query in memory.
DEBUG = os.environ.get("E2E_DEBUG", "1") == "1"

# Build outcomes come from the suite's stand-in (lib/hook.mjs); without one,
# an unreachable host, never the real Cloudflare API (RFC 2606 reserves .invalid).
CLOUDFLARE_API_URL = os.environ.get(
    "E2E_CLOUDFLARE_API_URL", "https://cloudflare-api.invalid/client/v4"
)

# Never reach the real IndexNow API.
WAGTAIL_HEADLESS_SEO = {
    **WAGTAIL_HEADLESS_SEO,
    "INDEXNOW_ENDPOINT": "https://indexnow.invalid/indexnow",
}
