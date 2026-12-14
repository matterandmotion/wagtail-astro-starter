import datetime

from core.storage import media_path


def iso_datetime(value: datetime.datetime | None) -> str | None:
    """UTC timestamp with second precision and a `Z` suffix, e.g. `2026-12-14T10:00:00Z`."""
    if value is None:
        return None
    return value.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_date(value: datetime.date | None) -> str | None:
    return value.isoformat() if value else None


def focal_point(image) -> dict | None:
    """Centre of the editor-chosen focal area as fractions of the image size, or None."""
    if image.focal_point_x is None or image.focal_point_y is None:
        return None
    if not image.width or not image.height:
        return None
    return {
        "x": round(min(max(image.focal_point_x / image.width, 0.0), 1.0), 4),
        "y": round(min(max(image.focal_point_y / image.height, 0.0), 1.0), 4),
    }


def image_obj(image, alt: str = "") -> dict | None:
    """Contract Image. `alt` is the usage's own alt text; empty falls back to the description."""
    if image is None:
        return None
    return {
        "id": image.pk,
        "src": media_path(image.file),
        "width": image.width,
        "height": image.height,
        "alt": alt or image.description or "",
        "focal_point": focal_point(image),
    }


def seo_image(image, *, alt: str | None = None) -> dict:
    """`WAGTAIL_HEADLESS_SEO["IMAGE_SERIALIZER"]`: SEO images are the same Image objects.

    The package passes `alt=None` for "use the image's description" and `""`
    for a decorative image.
    """
    data = image_obj(image)
    if alt is not None:
        data["alt"] = alt
    return data
