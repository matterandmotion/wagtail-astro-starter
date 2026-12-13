"""StreamField blocks to contract Block objects.

Every block type needs an entry in BLOCK_SERIALIZERS: an unknown type raises
instead of being skipped, so content is never silently dropped.
"""

from .common import image_obj
from .links import link_obj
from .richtext import richtext_segments


def _heading(value):
    return {"text": value["text"], "level": int(value["level"])}


def _paragraph(value):
    return {"content": richtext_segments(value["content"].source)}


def _image(value):
    if value["image"] is None:
        return None
    return {"image": image_obj(value["image"], value["alt"]), "caption": value["caption"]}


def _quote(value):
    return {"text": value["text"], "attribution": value["attribution"]}


def _call_to_action(value):
    return {"heading": value["heading"], "text": value["text"], "link": link_obj(value["link"])}


def _gallery(value):
    images = [
        {"image": image_obj(item["image"], item["alt"]), "caption": item["caption"]}
        for item in value["images"]
        if item["image"] is not None
    ]
    return {"images": images} if images else None


BLOCK_SERIALIZERS = {
    "heading": _heading,
    "paragraph": _paragraph,
    "image": _image,
    "quote": _quote,
    "call_to_action": _call_to_action,
    "gallery": _gallery,
}


def stream_blocks(stream_value) -> list[dict]:
    blocks = []
    for child in stream_value:
        value = BLOCK_SERIALIZERS[child.block_type](child.value)
        # Blocks whose required image was deleted are left out rather than half-rendered.
        if value is not None:
            blocks.append({"type": child.block_type, "id": child.id, "value": value})
    return blocks
