from wagtail.contrib.redirects.models import Redirect
from wagtail.models import Site

from headless.hashing import set_hash
from headless.paths import routable_lookup

from . import SCHEMA_VERSION


def source_path(old_path: str) -> str | None:
    """Turn Wagtail's normalised `old_path` into a `_redirects` source with a trailing slash.

    Paths with query strings or parameters are skipped: static `_redirects`
    rules cannot match on them. File-like paths (`/brochure.pdf`) keep their form.
    """
    if "?" in old_path or ";" in old_path:
        return None
    if old_path.endswith("/") or "." in old_path.rsplit("/", 1)[-1]:
        return old_path
    return old_path + "/"


def serialize_redirects() -> dict:
    site = Site.objects.select_related("root_page").get(is_default_site=True)
    # Site-specific redirects come last so they win over site-less ones with the same source.
    redirects = sorted(
        Redirect.get_for_site(site),
        key=lambda redirect: (redirect.site_id is not None, redirect.old_path, redirect.pk),
    )
    pages = routable_lookup(
        [redirect.redirect_page_id for redirect in redirects if redirect.redirect_page_id],
        site.root_page,
    )

    items: dict[str, dict] = {}
    for redirect in redirects:
        source = source_path(redirect.old_path)
        if source is None:
            continue
        if redirect.redirect_page_id:
            page = pages.get(redirect.redirect_page_id)
            if page is None:
                # Never send visitors to a page that is not live.
                continue
            route = redirect.redirect_page_route_path.strip("/")
            target = f"{page.path}{route}/" if route else page.path
        elif redirect.redirect_link:
            target = redirect.redirect_link
        else:
            continue
        items[source] = {
            "from": source,
            "to": target,
            "status": 301 if redirect.is_permanent else 302,
        }

    payload = {
        "schema_version": SCHEMA_VERSION,
        "hash": "",
        "items": [items[source] for source in sorted(items)],
    }
    return set_hash(payload)
