from core.storage import media_path
from headless.paths import routable_lookup


def link_obj(value) -> dict | None:
    """Contract Link from a LinkBlock value; None when it has no target or the page is not live."""
    if not value:
        return None
    label = value.get("label") or ""
    if page := value.get("page"):
        target = routable_lookup([page.pk]).get(page.pk)
        if target is None:
            return None
        return {"label": label or target.title, "href": target.path, "external": False}
    if document := value.get("document"):
        return {
            "label": label or document.title,
            "href": media_path(document.file),
            "external": False,
        }
    if url := value.get("url"):
        return {"label": label or url, "href": url, "external": True}
    return None


def page_link_obj(page, label: str = "") -> dict | None:
    """Contract Link to a page chosen through a plain foreign key."""
    if page is None:
        return None
    target = routable_lookup([page.pk]).get(page.pk)
    if target is None:
        return None
    return {"label": label or target.title, "href": target.path, "external": False}
