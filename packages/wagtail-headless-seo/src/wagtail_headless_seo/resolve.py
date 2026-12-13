"""Shared lookups: which site, its name, language and public origin."""

from wagtail.models import Site

from .models.settings import SiteStatusSettings, load_settings


def default_site():
    site = Site.objects.filter(is_default_site=True).first() or Site.objects.first()
    if site is None:
        raise Site.DoesNotExist("No Wagtail site is configured.")
    return site


def site_for_page(page, site=None):
    """``site`` if given, else the site the page belongs to, else the default site."""
    if site is not None:
        return site
    if page.url_path:
        found = page.get_site()
        if found is not None:
            return found
    elif page.path and (parent := page.get_parent()) is not None:
        # A page that has never been saved (a preview) belongs where its parent is.
        found = parent.get_site()
        if found is not None:
            return found
    return default_site()


def site_name(site):
    return site.site_name or site.hostname


def site_language(site):
    return site.root_page.locale.language_code


def production_origin(site, status_settings=None):
    """The public origin for absolute URLs, without a trailing slash.

    Falls back to the Wagtail site's own root URL until a production URL is set;
    such a site is still in staging (going live requires the URL), so these URLs
    only ever appear on pages marked noindex.
    """
    status_settings = status_settings or load_settings(SiteStatusSettings, site)
    return status_settings.production_url or site.root_url
