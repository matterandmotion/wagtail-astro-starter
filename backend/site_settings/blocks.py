from wagtail import blocks

from core.validators import validate_web_url
from pages.blocks import RequiredLinkBlock

SOCIAL_PLATFORMS = [
    ("instagram", "Instagram"),
    ("facebook", "Facebook"),
    ("linkedin", "LinkedIn"),
    ("x", "X (Twitter)"),
    ("youtube", "YouTube"),
    ("tiktok", "TikTok"),
    ("pinterest", "Pinterest"),
    ("threads", "Threads"),
    ("bluesky", "Bluesky"),
    ("behance", "Behance"),
    ("dribbble", "Dribbble"),
    ("vimeo", "Vimeo"),
    ("github", "GitHub"),
    ("whatsapp", "WhatsApp"),
]


class NavItemBlock(RequiredLinkBlock):
    """A top-level menu item with an optional single level of child links."""

    children = blocks.ListBlock(
        RequiredLinkBlock(),
        default=[],
        label="Sub-menu links",
    )

    class Meta:
        icon = "list-ul"
        label = "Menu item"


class SocialLinkBlock(blocks.StructBlock):
    platform = blocks.ChoiceBlock(choices=SOCIAL_PLATFORMS)
    # URLBlock alone also accepts ftp:// addresses, which the website cannot link to.
    url = blocks.URLBlock(label="Profile address", validators=[validate_web_url])

    class Meta:
        icon = "globe"
        label = "Social profile"
