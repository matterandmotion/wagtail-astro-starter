from headless.dependencies import entry_key
from headless.hashing import set_hash
from headless.paths import breadcrumbs, page_path, site_root
from headless.seo import page_seo

from .common import iso_datetime
from .pages import serializer_for


def serialize_entry(page) -> dict:
    """Contract Entry for a specific page instance (live, or a draft for previews)."""
    root = site_root()
    entry = {
        # Unsaved pages (previews of new pages) have no id yet.
        "id": entry_key(page.pk or 0),
        "hash": "",
        "type": page._meta.label,
        "path": page_path(page, root),
        "locale": page.locale.language_code,
        "title": page.title,
        "slug": page.slug,
        "first_published_at": iso_datetime(page.first_published_at),
        "last_published_at": iso_datetime(page.last_published_at),
        "breadcrumbs": breadcrumbs(page, root),
        "seo": page_seo(page),
        "data": serializer_for(page).data(page),
    }
    return set_hash(entry)
