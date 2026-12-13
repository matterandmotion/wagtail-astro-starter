import logging
import re

from core.links import WEB_SCHEMES, normalise_link_url
from core.storage import media_path
from headless.paths import routable_lookup

logger = logging.getLogger(__name__)

# The absolute links the frontend's `href` schema accepts.
_ABSOLUTE_HREF = re.compile(r"^(?:https?://\S+|mailto:\S+|tel:\S+)$")


def external_href(url: str, *, web_only: bool = False) -> str | None:
    """The normalised form of an absolute link (core.links), or None if the website cannot use it.

    The admin validates links, so None means a value stored before a rule
    existed (an ftp:// address, say); it is left out and logged rather than
    failing every build.
    """
    try:
        href = normalise_link_url(url)
    except ValueError:
        href = ""
    if not _ABSOLUTE_HREF.match(href) or (web_only and not href.startswith(WEB_SCHEMES)):
        logger.warning("Leaving out a link the website cannot use: %r", url)
        return None
    return href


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
    if (url := value.get("url")) and (href := external_href(url)):
        return {"label": label or url, "href": href, "external": True}
    return None


def page_link_obj(page, label: str = "") -> dict | None:
    """Contract Link to a page chosen through a plain foreign key."""
    if page is None:
        return None
    target = routable_lookup([page.pk]).get(page.pk)
    if target is None:
        return None
    return {"label": label or target.title, "href": target.path, "external": False}
