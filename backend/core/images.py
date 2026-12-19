"""Image uploads in the admin: refuse images larger than the website can use.

The frontend never shows an image wider than 2560 pixels, so bigger originals
(drone shots, scans of 100+ megapixels) only weigh down storage. Uploads wider
or taller than `IMAGE_UPLOAD_MAX_SIDE` are refused, and the message points
editors to `IMAGE_RESIZE_TOOL_URL` to resize them first.
"""

import warnings

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from PIL import Image as PILImage
from wagtail.images.fields import WagtailImageField
from wagtail.images.forms import BaseImageForm


def resize_hint() -> str:
    url = settings.IMAGE_RESIZE_TOOL_URL
    if url:
        return _("Resize it first, for example with %(url)s, then upload it again.") % {"url": url}
    return _("Resize it first, then upload it again.")


def header_size(f) -> tuple[int, int] | None:
    """The uploaded image's size, read from its header without decoding it.

    Wagtail's own pixel check decodes the whole image first (Willow loads it),
    which for a 100-megapixel scan means hundreds of megabytes of memory in a
    site whose memory is capped. None if Pillow cannot read the file: Wagtail's
    checks then report it.
    """
    source = f.image.f
    source.seek(0)
    try:
        with warnings.catch_warnings():
            # Pillow warns about images over about 89 megapixels. Images that
            # big are refused anyway, so the warning adds nothing.
            warnings.simplefilter("ignore", PILImage.DecompressionBombWarning)
            return PILImage.open(source).size
    except OSError, ValueError:
        return None
    finally:
        source.seek(0)


class SizeLimitedImageField(WagtailImageField):
    """Wagtail's image upload field, also refusing images wider or taller than the limit."""

    def check_image_pixel_size(self, f):
        max_side = settings.IMAGE_UPLOAD_MAX_SIDE
        try:
            size = header_size(f)
        except PILImage.DecompressionBombError as exc:
            # Over about 179 megapixels, Pillow will not even read the image.
            raise ValidationError(
                _("This image is far larger than %(max)s × %(max)s pixels.") % {"max": max_side}
                + " "
                + resize_hint(),
                code="image_too_large",
            ) from exc
        if size is not None and (size[0] > max_side or size[1] > max_side):
            raise ValidationError(
                _(
                    "This image is %(width)s × %(height)s pixels; images can be at most "
                    "%(max)s × %(max)s pixels."
                )
                % {"width": size[0], "height": size[1], "max": max_side}
                + " "
                + resize_hint(),
                code="image_too_large",
            )
        super().check_image_pixel_size(f)


class ImageForm(BaseImageForm):
    """The admin's image form (WAGTAILIMAGES_IMAGE_FORM_BASE), with the size limit."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields.get("file")
        if not isinstance(field, WagtailImageField):
            return  # the multiple uploader's edit form has no file field
        # Wagtail builds this field itself (formfield_for_dbfield) and has no
        # setting to replace it. Declaring the field here instead would bring it
        # back into the multiple uploader's edit form, which leaves it out.
        field.__class__ = SizeLimitedImageField
        help_text = [
            field.help_text,
            _("Maximum size: %(max)s × %(max)s pixels.") % {"max": settings.IMAGE_UPLOAD_MAX_SIDE},
        ]
        if settings.IMAGE_RESIZE_TOOL_URL:
            help_text.append(
                _("Resize larger images first, for example with %(url)s.")
                % {"url": settings.IMAGE_RESIZE_TOOL_URL}
            )
        field.help_text = " ".join(help_text)
        hint = resize_hint()
        # file_too_large is %-formatted again when it is raised.
        field.error_messages["file_too_large"] += " " + hint.replace("%", "%%")
        field.error_messages["file_too_large_unknown_size"] += " " + hint
