"""Site-relative page paths and absolute URLs."""

from .conf import get_callable


def default_page_path(page, site):
    """The page's path relative to ``site``: ``/`` for the root, ``/about/`` below it.

    Computed from ``url_path`` instead of ``Page.get_url_parts()`` because headless
    projects often do not mount Wagtail's ``wagtail_serve`` view, and then Wagtail
    cannot reverse any page URL. Returns None for pages outside the site.
    """
    root_path = site.root_page.url_path
    url_path = page.url_path or _unsaved_url_path(page)
    if not url_path or not url_path.startswith(root_path):
        return None
    return "/" + url_path[len(root_path) :]


def _unsaved_url_path(page):
    # Previews of pages that have never been saved carry a tree position but no
    # url_path yet; derive it the same way Page.set_url_path() would.
    if not page.path or not page.slug:
        return ""
    parent = page.get_parent()
    return f"{parent.url_path}{page.slug}/" if parent else ""


def page_path(page, site):
    """The page's path with the configured ``PAGE_PATH_RESOLVER``."""
    return get_callable("PAGE_PATH_RESOLVER")(page, site)


def absolute_url(origin, path_or_url):
    """Join a site-relative path to ``origin``; absolute URLs pass through unchanged."""
    if not path_or_url:
        return ""
    if path_or_url.startswith(("https://", "http://")):
        return path_or_url
    if path_or_url.startswith("//"):
        return "https:" + path_or_url
    return origin + ("" if path_or_url.startswith("/") else "/") + path_or_url
