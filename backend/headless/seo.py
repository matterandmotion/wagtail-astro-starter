"""SEO data for the payloads, from wagtail-headless-seo.

The package resolves titles, descriptions, canonical URLs, JSON-LD, robots.txt
and the site's status from its settings and the page's SEO fields. This
backend serves one site, so every call names the default site instead of
letting the package work it out per page.
"""

from wagtail_headless_seo import serializers

from headless.paths import default_site


def site_identity() -> dict:
    """Contract `globals.site`."""
    return serializers.site_identity(default_site())


def site_seo() -> dict:
    """Contract `globals.seo`."""
    return serializers.site_seo(default_site())


def page_seo(page) -> dict:
    """Contract PageSeo for a page on the default site (live, or a draft in a preview)."""
    return serializers.page_seo(page, site=default_site())
