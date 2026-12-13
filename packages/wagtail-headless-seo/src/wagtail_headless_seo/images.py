"""Image serialization.

Headless frontends resize images themselves (for example with Cloudflare image
transformations), so the backend only describes the original file and never creates
renditions.
"""

from .conf import get_callable


def serialize_image(image, *, alt=None):
    """Default ``IMAGE_SERIALIZER``: the contract Image object for a Wagtail image.

    ``alt`` overrides the image's own description; an empty string marks the image as
    decorative. The title is deliberately not used as a fallback: titles are file
    labels for editors, not descriptions for people who cannot see the image.
    """
    return {
        "id": image.pk,
        "src": image.file.url,
        "width": image.width,
        "height": image.height,
        "alt": (getattr(image, "description", "") or "") if alt is None else alt,
        "focal_point": focal_point(image),
    }


def focal_point(image):
    """The centre of the focal area as fractions (0–1) of width and height, or None."""
    if image.focal_point_x is None or image.focal_point_y is None:
        return None
    if not image.width or not image.height:
        return None
    return {
        "x": _fraction(image.focal_point_x, image.width),
        "y": _fraction(image.focal_point_y, image.height),
    }


def _fraction(value, total):
    return round(min(max(value / total, 0.0), 1.0), 4)


def image_data(image, *, alt=None):
    """Serialize ``image`` with the configured ``IMAGE_SERIALIZER``; None stays None."""
    if image is None:
        return None
    return get_callable("IMAGE_SERIALIZER")(image, alt=alt)
