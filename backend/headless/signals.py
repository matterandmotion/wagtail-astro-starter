"""Mark snapshot keys dirty whenever content that feeds them changes.

Handlers only mark the directly affected keys; draining works out the rest
from what actually changed (see headless.snapshots). Page saves cover
publish, unpublish, moves, slug changes, scheduled publishing and bulk
actions alike; saving a draft marks the page too but leaves its snapshot
unchanged, so it never triggers a build.

The SEO package's settings are handled through its own signals, which fire
only for real changes, after commit; going live or back to staging also
requests a full rebuild.
"""

from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_delete
from django.dispatch import receiver
from wagtail.contrib.redirects.models import Redirect
from wagtail.contrib.settings.registry import registry as settings_registry
from wagtail.documents.models import AbstractDocument
from wagtail.images.models import AbstractImage
from wagtail.models import Page, PageViewRestriction, Site
from wagtail.snippets.models import get_snippet_models
from wagtail_headless_seo.models import (
    CrawlerSettings,
    OrganizationSettings,
    SeoSettings,
    SiteStatusSettings,
)
from wagtail_headless_seo.signals import seo_settings_changed, site_status_changed

from .builds import request_full_rebuild
from .dependencies import (
    REDIRECTS_KEY,
    entry_key,
    keys_referencing,
    page_and_descendant_keys,
    settings_keys,
)
from .snapshots import mark_all_dirty, mark_dirty, record_all_entry_paths

# Settings that announce their own real changes (seo_settings_changed below),
# so saving them unchanged costs nothing.
SEO_SETTINGS = (SeoSettings, OrganizationSettings, CrawlerSettings, SiteStatusSettings)


def _is_referenced_content(model) -> bool:
    """Images, documents and snippets: used by pages and settings but not entries themselves."""
    return issubclass(model, AbstractImage | AbstractDocument) or model in get_snippet_models()


def _restriction_keys(restriction: PageViewRestriction) -> set[str]:
    page = Page.objects.filter(pk=restriction.page_id).first()
    return page_and_descendant_keys(page) if page is not None else set()


@receiver(post_save, dispatch_uid="headless_mark_on_save")
def mark_on_save(sender, instance, raw=False, **kwargs):
    if raw:
        return
    if issubclass(sender, Page):
        mark_dirty([entry_key(instance.pk)])
    elif sender in settings_registry:
        if not issubclass(sender, SEO_SETTINGS):
            mark_dirty(settings_keys(sender))
    elif issubclass(sender, Redirect):
        mark_dirty([REDIRECTS_KEY])
    elif issubclass(sender, PageViewRestriction):
        mark_dirty(_restriction_keys(instance))
    elif issubclass(sender, Site):
        mark_all_dirty()
    elif _is_referenced_content(sender):
        mark_dirty(keys_referencing([instance]))


@receiver(pre_delete, dispatch_uid="headless_mark_before_delete")
def mark_before_delete(sender, instance, **kwargs):
    # Wagtail drops references to an object once it is deleted, so collect
    # whatever uses it while the references still exist.
    if issubclass(sender, Page):
        mark_dirty({entry_key(instance.pk)} | keys_referencing([instance]))
    elif _is_referenced_content(sender):
        mark_dirty(keys_referencing([instance]))


@receiver(post_delete, dispatch_uid="headless_mark_after_delete")
def mark_after_delete(sender, instance, **kwargs):
    if sender in settings_registry:
        # Deleted settings fall back to their defaults.
        mark_dirty(settings_keys(sender))
    elif issubclass(sender, Redirect):
        mark_dirty([REDIRECTS_KEY])
    elif issubclass(sender, PageViewRestriction):
        mark_dirty(_restriction_keys(instance))
    elif issubclass(sender, Site):
        mark_all_dirty()


@receiver(seo_settings_changed, dispatch_uid="headless_mark_on_seo_settings_change")
def mark_on_seo_settings_change(sender, site, changed_fields, **kwargs):
    # Only the default site reaches the frontend; site_status_changed handles status changes.
    if site.is_default_site and "status" not in changed_fields:
        mark_dirty(settings_keys(sender))


@receiver(site_status_changed, dispatch_uid="headless_rebuild_on_site_status_change")
def rebuild_on_site_status_change(sender, site, old, new, **kwargs):
    """Going live or back to staging changes every page, so rebuild all of them."""
    if not site.is_default_site:
        return
    with transaction.atomic():
        mark_all_dirty()
        if new == "live":
            # Search engines hear about every page once the live build is out.
            record_all_entry_paths()
        request_full_rebuild(reason=f"Site status changed from {old} to {new}")
