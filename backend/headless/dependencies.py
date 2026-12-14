"""Which snapshot keys depend on a given object.

Wagtail's ReferenceIndex records every foreign key, chooser block and
rich-text link from pages, snippets and (registered in HeadlessConfig)
settings models to the objects they use. It indexes the stored row, which
for a page is its live content, so drafts never cause invalidations.
Wagtail updates the index from a background task; the nightly
`verify_snapshots` covers the brief window before that task runs.
"""

from django.contrib.contenttypes.models import ContentType
from wagtail.contrib.redirects.models import Redirect
from wagtail.contrib.settings.registry import registry as settings_registry
from wagtail.models import Page, ReferenceIndex
from wagtail_headless_seo.models import SeoSettings, SiteStatusSettings

from .models import Snapshot
from .paths import routable_pages

GLOBALS_KEY = "globals"
REDIRECTS_KEY = "redirects"

# Settings that every entry's SEO data reads (title template, default
# description and share image, production URL); other settings only feed
# `globals`. See "What to regenerate" in the wagtail-headless-seo README.
ENTRY_WIDE_SETTINGS = (SeoSettings, SiteStatusSettings)


def entry_key(page_id) -> str:
    return f"page:{page_id}"


def page_id_from_key(key: str) -> int | None:
    prefix, _, value = key.partition(":")
    if prefix != "page" or not value.isdigit():
        return None
    return int(value)


def all_keys() -> set[str]:
    """Every key: each routable page, each stored snapshot, globals and redirects."""
    keys = {entry_key(pk) for pk in routable_pages().values_list("pk", flat=True)}
    keys.update(Snapshot.objects.values_list("key", flat=True))
    keys.update({GLOBALS_KEY, REDIRECTS_KEY})
    return keys


def settings_keys(model) -> set[str]:
    """Keys whose payload uses a settings model's values."""
    if issubclass(model, ENTRY_WIDE_SETTINGS):
        return all_keys()
    return {GLOBALS_KEY}


def keys_referencing(objects) -> set[str]:
    """Keys whose payload uses any of `objects`, following references through snippets.

    A page that uses the object maps to its own entry and settings map to
    the keys they feed (`settings_keys`). Other referencing objects (a Person
    that uses an image, say) are followed until pages or settings are reached.
    """
    keys: set[str] = set()
    seen: set[tuple[int, str]] = set()
    pending = list(objects)
    while pending:
        references = (
            ReferenceIndex.get_references_to_in_bulk(pending)
            .values_list("base_content_type_id", "content_type_id", "object_id")
            .distinct()
        )
        pending = []
        for base_content_type_id, content_type_id, object_id in references:
            source = (base_content_type_id, object_id)
            if source in seen:
                continue
            seen.add(source)
            model = ContentType.objects.get_for_id(content_type_id).model_class()
            if model is None:
                continue
            if issubclass(model, Page):
                keys.add(entry_key(object_id))
            elif model in settings_registry:
                keys |= settings_keys(model)
            elif issubclass(model, Redirect):
                keys.add(REDIRECTS_KEY)
            elif (instance := model._default_manager.filter(pk=object_id).first()) is not None:
                pending.append(instance)
    return keys


def page_and_descendant_keys(page: Page) -> set[str]:
    ids = Page.objects.descendant_of(page, inclusive=True).values_list("pk", flat=True)
    return {entry_key(pk) for pk in ids}
