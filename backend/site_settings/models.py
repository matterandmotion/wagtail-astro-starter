from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from wagtail.admin.panels import FieldPanel, MultiFieldPanel
from wagtail.contrib.settings.models import BaseGenericSetting, register_setting
from wagtail.fields import RichTextField, StreamField

from pages.blocks import RequiredLinkBlock

from .blocks import NavItemBlock, SocialLinkBlock

FOOTER_TEXT_FEATURES = ["bold", "italic", "link", "document-link"]

GA4_PATTERN = r"^G-[A-Z0-9]+$"
GTM_PATTERN = r"^GTM-[A-Z0-9]+$"
META_PIXEL_PATTERN = r"^[0-9]{6,20}$"


@register_setting(icon="list-ul")
class NavigationSettings(BaseGenericSetting):
    primary = StreamField(
        [("item", NavItemBlock())],
        blank=True,
        verbose_name="main menu",
        help_text="Items in the site header. Each item can have one level of sub-menu links.",
    )
    footer = StreamField(
        [("link", RequiredLinkBlock())],
        blank=True,
        verbose_name="footer links",
    )

    panels = [FieldPanel("primary"), FieldPanel("footer")]

    class Meta:
        verbose_name = "navigation"


@register_setting(icon="doc-full")
class FooterSettings(BaseGenericSetting):
    text = RichTextField(blank=True, features=FOOTER_TEXT_FEATURES, verbose_name="footer text")
    social = StreamField(
        [("profile", SocialLinkBlock())],
        blank=True,
        verbose_name="social profiles",
    )

    panels = [FieldPanel("text"), FieldPanel("social")]

    class Meta:
        verbose_name = "footer"


@register_setting(icon="code")
class TrackingSettings(BaseGenericSetting):
    ga4_measurement_id = models.CharField(
        "Google Analytics 4 measurement ID",
        max_length=32,
        blank=True,
        validators=[RegexValidator(GA4_PATTERN, "Use the format G-XXXXXXXXXX.")],
        help_text=(
            "For example G-ABC123XYZ. If Google Tag Manager also loads GA4, leave this "
            "empty: setting both counts every visit twice."
        ),
    )
    gtm_container_id = models.CharField(
        "Google Tag Manager container ID",
        max_length=32,
        blank=True,
        validators=[RegexValidator(GTM_PATTERN, "Use the format GTM-XXXXXXX.")],
        help_text=(
            "For example GTM-ABC1234. Do not also add a GA4 tag inside the container "
            "if the GA4 measurement ID above is set: that double counts visits."
        ),
    )
    meta_pixel_id = models.CharField(
        "Meta Pixel ID",
        max_length=20,
        blank=True,
        validators=[RegexValidator(META_PIXEL_PATTERN, "Use the numeric pixel ID.")],
        help_text="The numeric ID from Meta Events Manager.",
    )
    consent_enabled = models.BooleanField(
        "show a consent banner",
        default=False,
        help_text=(
            "When on, tracking only starts after the visitor accepts. "
            "Tracking never runs while the site is in staging mode."
        ),
    )
    consent_message = models.TextField(
        "banner message",
        default="We use cookies to measure how the site is used.",
    )
    consent_accept_label = models.CharField("accept button", max_length=50, default="Accept")
    consent_reject_label = models.CharField("decline button", max_length=50, default="Decline")
    consent_policy_page = models.ForeignKey(
        "wagtailcore.Page",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="privacy policy page",
        help_text="Linked from the banner.",
    )

    panels = [
        MultiFieldPanel(
            [
                FieldPanel("ga4_measurement_id"),
                FieldPanel("gtm_container_id"),
                FieldPanel("meta_pixel_id"),
            ],
            heading="Tracking",
        ),
        MultiFieldPanel(
            [
                FieldPanel("consent_enabled"),
                FieldPanel("consent_message"),
                FieldPanel("consent_accept_label"),
                FieldPanel("consent_reject_label"),
                FieldPanel("consent_policy_page"),
            ],
            heading="Consent banner",
        ),
    ]

    class Meta:
        verbose_name = "tracking & consent"


@register_setting(icon="image")
class ImageSettings(BaseGenericSetting):
    quality = models.PositiveSmallIntegerField(
        "image quality",
        default=85,
        validators=[MinValueValidator(50), MaxValueValidator(100)],
        help_text=(
            "JPEG/WebP/AVIF quality for resized images, from 50 to 100. Higher looks "
            "better but loads slower; 85 suits most sites."
        ),
    )

    panels = [FieldPanel("quality")]

    class Meta:
        verbose_name = "images"
