from django.core.exceptions import ValidationError
from wagtail import blocks
from wagtail.blocks.struct_block import StructBlockValidationError
from wagtail.documents.blocks import DocumentChooserBlock
from wagtail.images.blocks import ImageChooserBlock

from core.validators import validate_link_url

RICH_TEXT_FEATURES = [
    "h2",
    "h3",
    "bold",
    "italic",
    "ol",
    "ul",
    "link",
    "document-link",
    "image",
    "embed",
    "hr",
]

LINK_TARGETS = ("page", "document", "url")


class LinkBlock(blocks.StructBlock):
    """A link to a page, a document or an absolute URL, with an optional label."""

    page = blocks.PageChooserBlock(required=False)
    document = DocumentChooserBlock(required=False)
    url = blocks.CharBlock(
        required=False,
        label="External link",
        max_length=500,
        validators=[validate_link_url],
        help_text="A full address starting with https://, http://, mailto: or tel:.",
    )
    label = blocks.CharBlock(
        required=False,
        max_length=255,
        help_text="Leave empty to use the page or document title.",
    )

    target_required = False

    class Meta:
        icon = "link"
        label = "Link"

    def clean(self, value):
        value = super().clean(value)
        chosen = [name for name in LINK_TARGETS if value.get(name)]
        if len(chosen) > 1:
            raise StructBlockValidationError(
                non_block_errors=[
                    ValidationError("Choose only one of a page, a document or an external link.")
                ]
            )
        if not chosen and self.target_required:
            raise StructBlockValidationError(
                non_block_errors=[ValidationError("Choose a page, a document or an external link.")]
            )
        if value.get("url") and not value.get("label"):
            raise StructBlockValidationError(
                block_errors={"label": ValidationError("External links need a label.")}
            )
        return value


class RequiredLinkBlock(LinkBlock):
    target_required = True


class HeadingBlock(blocks.StructBlock):
    text = blocks.CharBlock(max_length=255)
    level = blocks.ChoiceBlock(
        choices=[("2", "Heading 2"), ("3", "Heading 3")],
        default="2",
    )

    class Meta:
        icon = "title"


class ParagraphBlock(blocks.StructBlock):
    content = blocks.RichTextBlock(features=RICH_TEXT_FEATURES)

    class Meta:
        icon = "pilcrow"


class ImageBlock(blocks.StructBlock):
    image = ImageChooserBlock()
    alt = blocks.CharBlock(
        required=False,
        max_length=255,
        label="Alternative text",
        help_text=(
            "Describe the image for this context. Leave empty to use the image's description."
        ),
    )
    caption = blocks.CharBlock(required=False, max_length=255)

    class Meta:
        icon = "image"


class QuoteBlock(blocks.StructBlock):
    text = blocks.TextBlock()
    attribution = blocks.CharBlock(required=False, max_length=255)

    class Meta:
        icon = "openquote"


class CallToActionBlock(blocks.StructBlock):
    heading = blocks.CharBlock(max_length=255)
    text = blocks.TextBlock(required=False)
    link = LinkBlock()

    class Meta:
        icon = "pick"
        label = "Call to action"


class GalleryItemBlock(blocks.StructBlock):
    image = ImageChooserBlock()
    alt = blocks.CharBlock(
        required=False,
        max_length=255,
        label="Alternative text",
        help_text="Leave empty to use the image's description.",
    )
    caption = blocks.CharBlock(required=False, max_length=255)


class GalleryBlock(blocks.StructBlock):
    images = blocks.ListBlock(GalleryItemBlock(), min_num=1)

    class Meta:
        icon = "image"


class BodyBlock(blocks.StreamBlock):
    """The page body shared by every page type; the contract lists each block's output."""

    heading = HeadingBlock()
    paragraph = ParagraphBlock()
    image = ImageBlock()
    quote = QuoteBlock()
    call_to_action = CallToActionBlock()
    gallery = GalleryBlock()
