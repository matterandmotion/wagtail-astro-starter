"""Package settings, read from ``settings.WAGTAIL_HEADLESS_SEO`` on every access.

Reading lazily (instead of caching at import time) keeps ``override_settings`` and
per-environment settings modules working without a reload.
"""

from django.conf import settings
from django.utils.module_loading import import_string

DEFAULTS = {
    # Callable ``(image, *, alt=None) -> dict`` returning the contract Image object.
    "IMAGE_SERIALIZER": "wagtail_headless_seo.images.serialize_image",
    # Callable ``(page, site) -> str | None`` returning a page's site-relative path.
    "PAGE_PATH_RESOLVER": "wagtail_headless_seo.paths.default_page_path",
    "INDEXNOW_ENDPOINT": "https://api.indexnow.org/indexnow",
    "INDEXNOW_TIMEOUT": 10,
}


def get_setting(name):
    return getattr(settings, "WAGTAIL_HEADLESS_SEO", {}).get(name, DEFAULTS[name])


def get_callable(name):
    value = get_setting(name)
    return import_string(value) if isinstance(value, str) else value
