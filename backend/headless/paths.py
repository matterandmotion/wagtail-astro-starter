"""Which pages the frontend can route to, and their site-relative paths.

A page is routable when it is live, publicly viewable (no view
restrictions on it or its ancestors), sits under the default site's root
page and is one of the starter's page types. Every link, listing,
breadcrumb, redirect and manifest row uses this one definition.
"""

from dataclasses import dataclass

from wagtail.models import Page, Site

from pages.models import BasePage


def default_site() -> Site:
    """The one Wagtail site this backend serves."""
    return Site.objects.select_related("root_page").get(is_default_site=True)


def site_root() -> Page:
    """The default site's root page; its path is `/`."""
    return default_site().root_page


def routable_pages(root: Page | None = None):
    root = root or site_root()
    return Page.objects.live().public().descendant_of(root, inclusive=True).type(BasePage)


def path_from_url_path(url_path: str, root: Page) -> str | None:
    """Convert Wagtail's tree `url_path` (e.g. `/home/about/`) to a site path (`/about/`)."""
    if not url_path or not url_path.startswith(root.url_path):
        return None
    return "/" + url_path[len(root.url_path) :]


def page_path(page: Page, root: Page | None = None) -> str | None:
    """Site path of `page`, routable or not (previews of unsaved pages included)."""
    root = root or site_root()
    url_path = page.url_path
    if not url_path and page.depth:
        # Unsaved pages in a preview have no url_path yet; derive it from the parent.
        url_path = page.get_parent().url_path + page.slug + "/"
    return path_from_url_path(url_path, root)


def seo_page_path(page: Page, site: Site) -> str | None:
    """`WAGTAIL_HEADLESS_SEO["PAGE_PATH_RESOLVER"]`: SEO URLs use the same paths as payloads."""
    return page_path(page, site.root_page)


@dataclass(frozen=True)
class RoutablePage:
    id: int
    path: str
    title: str


def _as_ints(values) -> set[int]:
    ids = set()
    for value in values:
        try:
            ids.add(int(value))
        except TypeError, ValueError:
            continue
    return ids


def routable_lookup(page_ids, root: Page | None = None) -> dict[int, RoutablePage]:
    """Map each routable page id in `page_ids` to its path and live title (others are absent)."""
    ids = _as_ints(page_ids)
    if not ids:
        return {}
    root = root or site_root()
    rows = routable_pages(root).filter(id__in=ids).values_list("id", "url_path", "title")
    return {
        pk: RoutablePage(id=pk, path=path_from_url_path(url_path, root), title=title)
        for pk, url_path, title in rows
    }


def breadcrumbs(page: Page, root: Page | None = None) -> list[dict]:
    """From the home page to `page` inclusive, skipping ancestors visitors cannot open."""
    root = root or site_root()
    ancestors = list(
        page.get_ancestors().filter(depth__gte=root.depth).values_list("id", flat=True)
    )
    lookup = routable_lookup(ancestors, root)
    trail = [
        {"title": lookup[pk].title, "path": lookup[pk].path} for pk in ancestors if pk in lookup
    ]
    trail.append({"title": page.title, "path": page_path(page, root)})
    return trail
