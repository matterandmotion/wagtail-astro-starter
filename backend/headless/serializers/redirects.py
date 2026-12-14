"""Wagtail redirects as `_redirects` rules for Cloudflare static assets.

Wagtail applies a redirect only when no page answers the path. Cloudflare
applies `_redirects` rules before it looks for a file, so a rule whose source
is a live page would hide that page (or loop, when the redirect points back at
it). Such redirects are left out here, as Wagtail would ignore them, and
listed in the admin (`skipped_redirects()`, shown on the Deployments page)
with the other redirects the website cannot use.

The same goes for addresses the website itself serves: the paths it reserves
(`/api/`, `/media/`, `/_astro/`, ...) and the files it builds from the content
(robots.txt, the sitemaps, llms.txt, the error page, the IndexNow key file).
The frontend's `check:redirects` gate fails the build on exactly these, so
the admin never accepts a redirect that would block builds. An old
`/about/index.html` address is fine: Cloudflare serves the page at `/about/`.
"""

import re
from dataclasses import dataclass
from urllib.parse import unquote

from wagtail.contrib.redirects.models import Redirect
from wagtail.models import Site
from wagtail_headless_seo.models import SiteStatusSettings

from core.links import WEB_SCHEMES, normalise_web_url, percent_encode
from core.validators import is_reserved_top_level_slug
from headless.hashing import set_hash
from headless.paths import path_from_url_path, routable_lookup, routable_pages

from . import SCHEMA_VERSION

# Files the frontend builds at the root of the site (frontend/src/pages).
WEBSITE_FILES = frozenset({"/robots.txt", "/llms.txt", "/sitemap.xml", "/404.html"})
_SITEMAP_CHUNK = re.compile(r"^/sitemap-[0-9]+\.xml$")


@dataclass(frozen=True)
class SkippedRedirect:
    redirect: Redirect
    reason: str


def source_path(old_path: str) -> str | None:
    """Turn Wagtail's normalised `old_path` into a `_redirects` source with a trailing slash.

    Paths with query strings or parameters are skipped: static `_redirects`
    rules cannot match on them. File-like paths (`/brochure.pdf`) keep their
    form. Wagtail stores spaces and non-ASCII characters decoded; the source is
    percent-encoded the way browsers request it.
    """
    if "?" in old_path or ";" in old_path:
        return None
    if not (old_path.endswith("/") or "." in old_path.rsplit("/", 1)[-1]):
        old_path += "/"
    return percent_encode(old_path)


def _default_site() -> Site:
    return Site.objects.select_related("root_page").get(is_default_site=True)


def _indexnow_key_file(site: Site) -> str:
    """The IndexNow key file's path while the website serves one (a live site), else ""."""
    status = SiteStatusSettings.objects.filter(site=site).first()
    if status is None or not status.is_live or not status.indexnow_key:
        return ""
    return f"/{status.indexnow_key}.txt"


def _served_by_website(path: str, indexnow_key_file: str) -> bool:
    """Whether the frontend itself answers this decoded source path."""
    return (
        is_reserved_top_level_slug(path.split("/")[1])
        or path in WEBSITE_FILES
        or bool(_SITEMAP_CHUNK.match(path))
        or path == indexnow_key_file
    )


def resolve_redirects(site: Site) -> tuple[list[dict], list[SkippedRedirect]]:
    """The `_redirects` items for the site, and the redirects left out with the reason."""
    # Site-specific redirects come last so they win over site-less ones with the same source.
    redirects = sorted(
        Redirect.get_for_site(site),
        key=lambda redirect: (redirect.site_id is not None, redirect.old_path, redirect.pk),
    )
    root = site.root_page
    targets = routable_lookup(
        [redirect.redirect_page_id for redirect in redirects if redirect.redirect_page_id], root
    )
    page_paths = {
        path_from_url_path(url_path, root)
        for url_path in routable_pages(root).values_list("url_path", flat=True)
    }
    indexnow_key_file = _indexnow_key_file(site)

    items: dict[str, dict] = {}
    skipped: list[SkippedRedirect] = []
    for redirect in redirects:
        target, reason = _target(redirect, targets)
        source = source_path(redirect.old_path)
        if source is None:
            reason = "Its address has a query string, which the website cannot redirect."
        elif unquote(source) in page_paths:
            reason = "A live page has this address, and a page always wins over a redirect."
        elif _served_by_website(unquote(source), indexnow_key_file):
            reason = (
                "The website itself uses this address (such as robots.txt, the sitemap or "
                "/api/), which always wins over a redirect."
            )
        elif source == target:
            # A page route (RoutablePageMixin) is not in page_paths, so it can still loop.
            reason = "It redirects to itself."
        if reason:
            skipped.append(SkippedRedirect(redirect, reason))
            continue
        items[source] = {
            "from": source,
            "to": target,
            "status": 301 if redirect.is_permanent else 302,
        }
    return [items[source] for source in sorted(items)], skipped


def _target(redirect: Redirect, pages) -> tuple[str, str]:
    """The redirect's encoded target, or an empty target and the reason it has none."""
    if redirect.redirect_page_id:
        page = pages.get(redirect.redirect_page_id)
        if page is None:
            # Never send visitors to a page that is not live.
            return "", "Its target page is not live."
        route = redirect.redirect_page_route_path.strip("/")
        return percent_encode(f"{page.path}{route}/" if route else page.path), ""
    if redirect.redirect_link:
        if not redirect.redirect_link.startswith(WEB_SCHEMES):
            return "", "Its target is not a web address (http:// or https://)."
        try:
            return normalise_web_url(redirect.redirect_link), ""
        except ValueError:
            return "", "Its target is not a valid web address."
    return "", "It has no target."


def skipped_redirects() -> list[SkippedRedirect]:
    """Redirects the website leaves out, for the admin."""
    return resolve_redirects(_default_site())[1]


def serialize_redirects() -> dict:
    items, _skipped = resolve_redirects(_default_site())
    payload = {"schema_version": SCHEMA_VERSION, "hash": "", "items": items}
    return set_hash(payload)
