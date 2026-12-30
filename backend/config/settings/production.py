"""Production: PostgreSQL over a unix socket, media in R2, behind Cloudflare and Nginx.

Every secret must be present in the environment; the process refuses to
start otherwise, so a broken deploy fails its health check instead of
serving with defaults.
"""

from config.env import env, env_list, require_env, require_https_url
from core.storage import r2_storage

from .base import *  # noqa: F403

_required = require_env(
    "SECRET_KEY",
    "ALLOWED_HOSTS",
    "CSRF_TRUSTED_ORIGINS",
    "WAGTAILADMIN_BASE_URL",
    "FRONTEND_URL",
    "DATABASE_NAME",
    "DATABASE_USER",
    "R2_ACCOUNT_ID",
    "R2_BUCKET",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "HEADLESS_BUILD_TOKEN",
    "FORMS_SIGNING_SECRET",
)
# Previews open there and media URLs use its host; .env.example's
# http://localhost value must not survive into production.
require_https_url("FRONTEND_URL", _required["FRONTEND_URL"])

DEBUG = False
SECRET_KEY = _required["SECRET_KEY"]
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _required["DATABASE_NAME"],
        "USER": _required["DATABASE_USER"],
        # An empty host means the local unix socket with peer authentication.
        "HOST": env("DATABASE_HOST"),
        "PORT": env("DATABASE_PORT"),
        "PASSWORD": env("DATABASE_PASSWORD"),
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
    }
}

STORAGES = {
    "default": r2_storage(
        account_id=_required["R2_ACCOUNT_ID"],
        bucket=_required["R2_BUCKET"],
        access_key_id=_required["R2_ACCESS_KEY_ID"],
        secret_access_key=_required["R2_SECRET_ACCESS_KEY"],
        frontend_url=_required["FRONTEND_URL"],
    ),
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"},
}

# Cloudflare terminates TLS and Nginx forwards the original scheme.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
# The deploy script probes the health check on the loopback interface over plain HTTP.
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 60 * 60 * 24 * 365
# Only affects subdomains of the CMS host itself, never the public site's domain.
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
# HSTS preloading is decided per registrable domain by its owner, not per CMS host.
SILENCED_SYSTEM_CHECKS = ["security.W021"]

# No backend email provider is configured yet (see WAGTAIL_PASSWORD_RESET_ENABLED).
EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
