from django.db import models
from django.utils.translation import gettext_lazy as _
from wagtail.admin.panels import FieldPanel, MultiFieldPanel
from wagtail.images import get_image_model_string

from ..panels import SearchPreviewPanel, SocialPreviewPanel
from ..validators import validate_canonical_url
from ..widgets import CharacterCountTextarea, CharacterCountTextInput


class SeoMixin(models.Model):
    """SEO fields and extension points for page models.

    Use it before ``Page`` in the bases: ``class StandardPage(SeoMixin, Page)``. It
    relies on Wagtail's own ``seo_title`` and ``search_description`` fields.

    Override the class attributes and ``get_seo_*`` methods per page model; see the
    README for how ``page_seo()`` resolves each value.
    """

    #: schema.org type of the page node: "WebPage", "AboutPage", "ContactPage",
    #: "CollectionPage", "ProfilePage", "ItemPage", "SearchResultsPage", ...
    seo_page_type = "WebPage"
    #: Open Graph type: "website" or, for articles, "article".
    seo_og_type = "website"

    social_title = models.CharField(
        _("social title"),
        max_length=255,
        blank=True,
        help_text=_(
            "Title when the page is shared on social media. Defaults to the title "
            "tag, then the page title."
        ),
    )
    social_description = models.TextField(
        _("social description"),
        blank=True,
        help_text=_(
            "Text when the page is shared on social media. Defaults to the meta "
            "description."
        ),
    )
    social_image = models.ForeignKey(
        get_image_model_string(),
        verbose_name=_("social image"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text=_(
            "Image when the page is shared on social media, cropped to 1200 × 630 "
            "around its focal point. Defaults to the page's main image, then the "
            "site's default share image."
        ),
    )
    robots_index = models.BooleanField(
        _("show in search results"),
        default=True,
        help_text=_(
            "Untick to ask search engines not to index this page (noindex). It is "
            "also left out of the sitemap and llms.txt."
        ),
    )
    robots_follow = models.BooleanField(
        _("let search engines follow links"),
        default=True,
        help_text=_("Untick to add nofollow for all links on this page."),
    )
    canonical_url = models.CharField(
        _("canonical URL"),
        max_length=500,
        blank=True,
        validators=[validate_canonical_url],
        help_text=_(
            "Only if this page duplicates another one: that page's path (/other/) "
            "or full URL. Leave blank to use this page's own address."
        ),
    )

    seo_panels = [
        MultiFieldPanel(
            [
                FieldPanel("slug"),
                FieldPanel("seo_title", widget=CharacterCountTextInput(recommended=60)),
                FieldPanel(
                    "search_description",
                    widget=CharacterCountTextarea(recommended=160),
                ),
                SearchPreviewPanel(),
            ],
            heading=_("For search engines"),
        ),
        MultiFieldPanel(
            [
                FieldPanel(
                    "social_title", widget=CharacterCountTextInput(recommended=70)
                ),
                FieldPanel(
                    "social_description",
                    widget=CharacterCountTextarea(recommended=200),
                ),
                FieldPanel("social_image"),
                SocialPreviewPanel(),
            ],
            heading=_("For social media"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("robots_index"),
                FieldPanel("robots_follow"),
                FieldPanel("canonical_url"),
            ],
            heading=_("Indexing"),
        ),
    ]

    class Meta:
        abstract = True

    def get_seo_image(self):
        """The page's main image, used when no social image is set."""
        return None

    def get_seo_description_fallback(self):
        """Description used when ``search_description`` is empty, such as an intro."""
        return ""

    def get_seo_sitemap_images(self):
        """Images listed for this page in the sitemap (image objects, in order)."""
        images = []
        for image in (self.social_image, self.get_seo_image()):
            if image is not None and all(image.pk != seen.pk for seen in images):
                images.append(image)
        return images

    def get_structured_data_nodes(self, context):
        """Extra JSON-LD nodes for this page, built with ``jsonld`` helpers.

        ``context`` is a :class:`wagtail_headless_seo.serializers.SeoContext`.
        """
        return []

    def get_faq_items(self):
        """``(question, answer)`` pairs shown on the page, published as an FAQPage."""
        return []
