"""Expand database-format rich text into the contract's RichText segment array.

This reuses Wagtail's rewriter machinery with headless rules: page links
point at final site paths, document links at `/media/...`, links to pages
that are not routable lose their href, and images become separate segments
(original file plus dimensions and focal point, never a rendition).
"""

import logging
import re

from django.template.loader import render_to_string
from django.utils.html import escape
from wagtail.documents import get_document_model
from wagtail.embeds import embeds
from wagtail.embeds.exceptions import EmbedException
from wagtail.embeds.models import Embed
from wagtail.images import get_image_model
from wagtail.rich_text.rewriters import EmbedRewriter, LinkRewriter, MultiRuleRewriter

from core.links import WEB_SCHEMES, normalise_web_url
from core.storage import media_path
from headless.paths import routable_lookup

from .common import image_obj

logger = logging.getLogger(__name__)

IMAGE_FORMATS = ("fullwidth", "left", "right")
# NUL never occurs in stored rich text, so it cannot collide with content.
_IMAGE_MARKER = "\x00image:{}\x00"
_IMAGE_MARKER_RE = re.compile("\x00image:(\\d+)\x00")


def _ids(attrs_list) -> list[str]:
    return [attrs.get("id", "") for attrs in attrs_list]


def _objects_by_id(model, ids) -> dict[str, object]:
    numeric = [value for value in ids if str(value).isdigit()]
    return {str(pk): obj for pk, obj in model._default_manager.in_bulk(numeric).items()}


def _page_links(attrs_list):
    lookup = {str(pk): page for pk, page in routable_lookup(_ids(attrs_list)).items()}
    return [
        f'<a href="{escape(lookup[pk].path)}">' if pk in lookup else "<a>"
        for pk in _ids(attrs_list)
    ]


def _document_links(attrs_list):
    documents = _objects_by_id(get_document_model(), _ids(attrs_list))
    return [
        f'<a href="{escape(media_path(documents[pk].file))}">' if pk in documents else "<a>"
        for pk in _ids(attrs_list)
    ]


def _embed_link(url: str) -> str:
    """A plain link to an embed that cannot be fetched, for web addresses only.

    The stored URL is whatever the editor pasted (Draftail does not check it),
    and the frontend outputs rich text as HTML, so anything but http(s), such
    as a `javascript:` URL, is dropped rather than linked.
    """
    url = url.strip()
    if not url.lower().startswith(WEB_SCHEMES):
        return ""
    try:
        href = normalise_web_url(url)
    except ValueError:
        return ""
    return f'<p><a href="{escape(href)}">{escape(url)}</a></p>'


def embed_html(url: str) -> str:
    """The embed's HTML, as Wagtail renders it on a page.

    Wagtail refetches an embed once its cache period is over and renders
    nothing if the provider cannot be reached then; a nightly re-serialization
    would silently drop the video. Instead the last stored copy is used, even
    if it has expired, and without one the page links to the URL.
    """
    try:
        embed = embeds.get_embed(url)
    except EmbedException:
        embed = Embed.objects.filter(hash=embeds.get_embed_hash(url)).first()
        if embed is None:
            logger.warning("Embed %s could not be fetched; linking to it instead", url)
            return _embed_link(url)
        logger.warning("Embed %s could not be refreshed; using the stored copy", url)
    return render_to_string("wagtailembeds/embed_frontend.html", {"embed": embed})


def _media_embeds(attrs_list):
    return [embed_html(attrs["url"]) if attrs.get("url") else "" for attrs in attrs_list]


def richtext_segments(html: str) -> list[dict]:
    if not html:
        return []

    images: list[dict] = []

    def image_embeds(attrs_list):
        found = _objects_by_id(get_image_model(), _ids(attrs_list))
        markers = []
        for attrs in attrs_list:
            image = found.get(attrs.get("id", ""))
            if image is None:
                # A deleted image disappears rather than leaving a broken tag.
                markers.append("")
                continue
            image_format = attrs.get("format")
            images.append(
                {
                    "kind": "image",
                    "image": image_obj(image, attrs.get("alt", "")),
                    "format": image_format if image_format in IMAGE_FORMATS else "fullwidth",
                }
            )
            markers.append(_IMAGE_MARKER.format(len(images) - 1))
        return markers

    rewriter = MultiRuleRewriter(
        [
            LinkRewriter(bulk_rules={"page": _page_links, "document": _document_links}),
            EmbedRewriter(bulk_rules={"image": image_embeds, "media": _media_embeds}),
        ]
    )
    expanded = rewriter(html)

    segments = []
    # re.split with one capture group alternates text and captured image indexes.
    for position, part in enumerate(_IMAGE_MARKER_RE.split(expanded)):
        if position % 2:
            segments.append(images[int(part)])
        elif part.strip():
            segments.append({"kind": "html", "html": part.strip()})
    return segments
