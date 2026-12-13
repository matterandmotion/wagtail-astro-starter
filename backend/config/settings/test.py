from .base import *  # noqa: F403
from .base import WAGTAIL_HEADLESS_SEO

SECRET_KEY = "test-only-not-a-secret"
ALLOWED_HOSTS = ["testserver", "localhost"]

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

# Tasks run inline so tests see their effects without a worker.
TASKS = {"default": {"BACKEND": "django_tasks.backends.immediate.ImmediateBackend"}}

FRONTEND_URL = "https://staging.example.com"
WAGTAILADMIN_BASE_URL = "https://cms.example.com"
WAGTAIL_HEADLESS_PREVIEW = {
    "CLIENT_URLS": {"default": f"{FRONTEND_URL}/api/preview/"},
    "SERVE_BASE_URL": FRONTEND_URL,
    "REDIRECT_ON_PREVIEW": True,
}
# An unresolvable host (RFC 2606), so no test can ping the real IndexNow API.
WAGTAIL_HEADLESS_SEO = {
    **WAGTAIL_HEADLESS_SEO,
    "INDEXNOW_ENDPOINT": "https://indexnow.invalid/indexnow",
}
HEADLESS_BUILD_TOKEN = "test-build-token"
HEADLESS_PREVIEW_TOKEN = "test-preview-token"
FORMS_SIGNING_SECRET = "test-forms-signing-secret"
CLOUDFLARE_DEPLOY_HOOK_URL = ""
CLOUDFLARE_ACCOUNT_ID = ""
CLOUDFLARE_API_TOKEN = ""
BUILD_DEBOUNCE_SECONDS = 60
