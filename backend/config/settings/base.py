"""Settings shared by every environment.

`config/settings/__init__.py` picks local, test or production from WORK_ENV;
each of those starts from this module.
"""

from pathlib import Path

from config.env import env, env_int, env_list

BASE_DIR = Path(__file__).resolve().parent.parent.parent

SECRET_KEY = env("SECRET_KEY")
DEBUG = False
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "users",
    "core",
    "pages",
    "site_settings",
    "headless",
    "wagtail_headless_preview",
    "wagtail_headless_seo",
    "wagtail.contrib.forms",
    "wagtail.contrib.redirects",
    "wagtail.contrib.settings",
    "wagtail.embeds",
    "wagtail.sites",
    "wagtail.users",
    "wagtail.snippets",
    "wagtail.documents",
    "wagtail.images",
    "wagtail.search",
    "wagtail.admin",
    "wagtail",
    "modelcluster",
    "taggit",
    "django_filters",
    "django_tasks",
    "django_tasks_db",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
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

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

AUTH_USER_MODEL = "users.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# One content language per site; multilingual sites are not built in.
LANGUAGE_CODE = "en"
LANGUAGES = [("en", "English")]
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "static"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# Complex page models can exceed Django's default of 1,000 fields per form.
DATA_UPLOAD_MAX_NUMBER_FIELDS = 10_000

TASKS = {"default": {"BACKEND": "django_tasks_db.DatabaseBackend"}}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "headless": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "wagtail": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}

# --- Wagtail -----------------------------------------------------------------

WAGTAIL_SITE_NAME = "Website CMS"
WAGTAILADMIN_BASE_URL = env("WAGTAILADMIN_BASE_URL", "http://localhost:8000")
WAGTAIL_I18N_ENABLED = False
# Only announce LTS releases in the admin: sites follow the Wagtail LTS line.
WAGTAIL_ENABLE_UPDATE_CHECK = "lts"
# There is no backend email provider yet, so resetting a password by email
# cannot work. Superusers reset passwords from the Users admin instead.
WAGTAIL_PASSWORD_RESET_ENABLED = False
# ASCII slugs keep paths identical in the CMS, the static build, _redirects
# and Cloudflare caches without percent-encoding surprises.
WAGTAIL_ALLOW_UNICODE_SLUGS = False
WAGTAILSEARCH_BACKENDS = {"default": {"BACKEND": "wagtail.search.backends.database"}}
WAGTAILREDIRECTS_AUTO_CREATE = True

WAGTAILIMAGES_EXTENSIONS = ["avif", "gif", "jpg", "jpeg", "png", "webp"]
# A 2560 × 2560 image (IMAGE_UPLOAD_MAX_SIDE) needs far less than 20 MB as
# JPEG, WebP or AVIF; bigger files are mostly photos saved as PNG, which the
# resizing tool shrinks.
WAGTAILIMAGES_MAX_UPLOAD_SIZE = 20 * 1024 * 1024
# The admin refuses images wider or taller than IMAGE_UPLOAD_MAX_SIDE (the
# widest image the frontend shows, MAX_WIDTH in frontend/src/lib/images.ts),
# and its messages point editors to IMAGE_RESIZE_TOOL_URL (empty: no link).
WAGTAILIMAGES_IMAGE_FORM_BASE = "core.images.ImageForm"
IMAGE_UPLOAD_MAX_SIDE = 2560
IMAGE_RESIZE_TOOL_URL = "https://image-optimizer.matterandmotion.studio/"

# Editors cannot type a search description (meta description) longer than
# this, the length the SEO tab's counter suggests (pages.models.HeadlessPageForm).
SEARCH_DESCRIPTION_MAX_LENGTH = 160

# Uploads pass through Cloudflare, which rejects request bodies over 100 MB.
WAGTAILDOCS_MAX_UPLOAD_SIZE = 50 * 1024 * 1024
# Documents are served straight from R2 by the site's Worker; there is no
# Django view in front of them.
WAGTAILDOCS_SERVE_METHOD = "direct"
# Documents are served from the public site's own domain, so formats a browser
# would render as active content (HTML, SVG) are not accepted.
WAGTAILDOCS_EXTENSIONS = ["csv", "docx", "key", "odt", "pdf", "pptx", "rtf", "txt", "xlsx", "zip"]

# --- Headless frontend -------------------------------------------------------

# Public URL of the Astro frontend currently serving this site (the staging
# host before go-live). Previews open here and media URLs use its host.
FRONTEND_URL = env("FRONTEND_URL", "http://localhost:4321").rstrip("/")

WAGTAIL_HEADLESS_PREVIEW = {
    # The frontend's on-demand preview route; like every frontend URL it ends
    # with a slash, so Wagtail opens /api/preview/?content_type=…&token=….
    "CLIENT_URLS": {"default": f"{FRONTEND_URL}/api/preview/"},
    "SERVE_BASE_URL": FRONTEND_URL,
    "REDIRECT_ON_PREVIEW": True,
}

# SEO data comes from wagtail-headless-seo; its site settings (Search & social,
# Organization, AI & crawlers, Site status) hold the status and production URL.
WAGTAIL_HEADLESS_SEO = {
    # SEO images and page paths use the same code as every other payload.
    "IMAGE_SERIALIZER": "headless.serializers.common.seo_image",
    "PAGE_PATH_RESOLVER": "headless.paths.seo_page_path",
}

HEADLESS_BUILD_TOKEN = env("HEADLESS_BUILD_TOKEN")
# Optional, accepted only by the preview and globals endpoints: the frontend
# Worker needs those at runtime and so never holds the build token.
HEADLESS_PREVIEW_TOKEN = env("HEADLESS_PREVIEW_TOKEN")
FORMS_SIGNING_SECRET = env("FORMS_SIGNING_SECRET")
CLOUDFLARE_DEPLOY_HOOK_URL = env("CLOUDFLARE_DEPLOY_HOOK_URL")
CLOUDFLARE_ACCOUNT_ID = env("CLOUDFLARE_ACCOUNT_ID")
CLOUDFLARE_API_TOKEN = env("CLOUDFLARE_API_TOKEN")
# Where build outcomes are fetched; only the e2e suite points it elsewhere.
CLOUDFLARE_API_URL = "https://api.cloudflare.com/client/v4"
BUILD_DEBOUNCE_SECONDS = env_int("BUILD_DEBOUNCE_SECONDS", 60)
