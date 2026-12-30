import datetime

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator, validate_email
from django.db import models
from modelcluster.fields import ParentalKey
from wagtail.admin.forms import WagtailAdminPageForm
from wagtail.admin.forms.pages import CopyForm
from wagtail.admin.panels import (
    FieldPanel,
    FieldRowPanel,
    InlinePanel,
    MultiFieldPanel,
)
from wagtail.api import APIField
from wagtail.contrib.forms.models import AbstractEmailForm, AbstractFormField
from wagtail.contrib.forms.panels import FormSubmissionsPanel
from wagtail.fields import RichTextField, StreamField
from wagtail.images import get_image_model
from wagtail.images.models import AbstractImage
from wagtail.models import Page
from wagtail.search import index
from wagtail_headless_preview.models import HeadlessMixin
from wagtail_headless_seo import jsonld
from wagtail_headless_seo.models import SeoMixin

from core.validators import validate_child_slug, validate_deliverable_email, validate_https_url

from .blocks import RICH_TEXT_FEATURES, BodyBlock


class HeadlessPageForm(WagtailAdminPageForm):
    """Adds the reserved top-level slug rule and the search description limit to the page editor."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Search engines show about 160 characters (the counter's guide); the
        # browser stops typing at the limit, and the server refuses longer text
        # that arrives another way. Text saved in code (imports) is not checked.
        field = self.fields.get("search_description")
        if field is not None:
            limit = settings.SEARCH_DESCRIPTION_MAX_LENGTH
            field.validators.append(MaxLengthValidator(limit))
            field.widget.attrs["maxlength"] = str(limit)

    def clean(self):
        cleaned_data = super().clean()
        slug = cleaned_data.get("slug")
        if slug and self.parent_page is not None:
            try:
                validate_child_slug(slug, self.parent_page)
            except ValidationError as error:
                self.add_error(None, error)
        return cleaned_data


class HeadlessCopyForm(CopyForm):
    """Applies the reserved top-level slug rule when a page is copied."""

    def clean(self):
        cleaned_data = super().clean()
        slug = cleaned_data.get("new_slug")
        parent = cleaned_data.get("new_parent_page") or self.page.get_parent()
        if slug:
            try:
                validate_child_slug(slug, parent)
            except ValidationError as error:
                self.add_error("new_slug", error.message_dict["slug"])
        return cleaned_data


class BasePage(SeoMixin, HeadlessMixin, Page):
    """Base for every page type: SEO fields, headless preview, redirect to the frontend, slug rules.

    Page types tune their SEO output (wagtail-headless-seo) with `seo_page_type`,
    `seo_og_type`, `get_seo_image()`, `get_seo_description_fallback()` and
    `get_structured_data_nodes()`.
    """

    base_form_class = HeadlessPageForm
    copy_form_class = HeadlessCopyForm

    promote_panels = SeoMixin.seo_panels

    class Meta:
        abstract = True

    def clean(self):
        super().clean()
        # New pages only know their parent once they are placed in the tree.
        if self.depth:
            validate_child_slug(self.slug, self.get_parent())

    def get_seo_sitemap_images(self):
        """Images the page shows: its main image, then those in its content, in order.

        Read from the page's own fields the way Wagtail's reference index reads
        them, so previews and just-published pages are right without waiting for
        the index. The social image is left out: it is not shown on the page.
        """
        main_image = self.get_seo_image()
        ids = [str(main_image.pk)] if main_image is not None else []
        for field in self._meta.concrete_fields:
            if isinstance(field, StreamField | RichTextField):
                for model, pk, _, _ in field.extract_references(field.value_from_object(self)):
                    if issubclass(model, AbstractImage):
                        ids.append(str(pk))
        # Rich text stores ids as text; anything that is not a number cannot match.
        ids = list(dict.fromkeys(int(pk) for pk in ids if pk.isdigit()))
        images = get_image_model().objects.in_bulk(ids)
        return [images[pk] for pk in ids if pk in images]


class Person(index.Indexed, models.Model):
    """A person credited on content, e.g. an article's author."""

    name = models.CharField(max_length=255)
    role = models.CharField(max_length=255, blank=True)
    image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    url = models.CharField(
        "link",
        max_length=500,
        blank=True,
        validators=[validate_https_url],
        help_text="Optional profile or website address, starting with https://.",
    )

    panels = [FieldPanel("name"), FieldPanel("role"), FieldPanel("image"), FieldPanel("url")]
    search_fields = [index.SearchField("name"), index.AutocompleteField("name")]
    # Nothing reads `api_fields` while the starter serves its own API
    # (headless.serializers). Every model keeps them so that moving to Wagtail's
    # API v3 stays open (docs/DECISIONS.md, decision 2).
    api_fields = [APIField("name"), APIField("role"), APIField("image"), APIField("url")]

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "people"

    def __str__(self):
        return self.name


class HomePage(BasePage):
    hero_heading = models.CharField(max_length=255, blank=True)
    hero_text = models.TextField(blank=True)
    hero_image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    body = StreamField(BodyBlock(), blank=True)

    content_panels = [
        *Page.content_panels,
        MultiFieldPanel(
            [FieldPanel("hero_heading"), FieldPanel("hero_text"), FieldPanel("hero_image")],
            heading="Hero",
        ),
        FieldPanel("body"),
    ]
    search_fields = [*Page.search_fields, index.SearchField("hero_text"), index.SearchField("body")]
    api_fields = [
        APIField("hero_heading"),
        APIField("hero_text"),
        APIField("hero_image"),
        APIField("body"),
    ]

    parent_page_types = ["wagtailcore.Page"]
    max_count = 1

    class Meta:
        verbose_name = "home page"

    def get_seo_image(self):
        return self.hero_image


class StandardPage(BasePage):
    intro = models.TextField(blank=True, help_text="A short plain-text lead paragraph.")
    body = StreamField(BodyBlock(), blank=True)

    content_panels = [*Page.content_panels, FieldPanel("intro"), FieldPanel("body")]
    search_fields = [*Page.search_fields, index.SearchField("intro"), index.SearchField("body")]
    api_fields = [APIField("intro"), APIField("body")]

    class Meta:
        verbose_name = "standard page"

    def get_seo_description_fallback(self):
        return self.intro


class FormField(AbstractFormField):
    page = ParentalKey("FormPage", on_delete=models.CASCADE, related_name="form_fields")

    def clean(self):
        super().clean()
        # The field's name comes from its label; a label like "???" gives no name at all.
        if self.label and not (self.clean_name or self.get_field_clean_name()):
            raise ValidationError(
                {"label": "Use at least one letter or digit: the label also names the field."}
            )


class FormPage(BasePage, AbstractEmailForm):
    """A form rendered by the frontend; the Worker validates, emails and queues submissions.

    The backend only stores submissions it receives from the queue consumer
    (see headless.forms_intake), so it never sends email itself.
    """

    seo_page_type = "ContactPage"

    intro = RichTextField(blank=True, features=RICH_TEXT_FEATURES)
    thank_you = RichTextField(
        blank=True,
        features=RICH_TEXT_FEATURES,
        help_text="Shown after a successful submission.",
    )
    submit_label = models.CharField(max_length=100, default="Send")

    content_panels = [
        *Page.content_panels,
        FormSubmissionsPanel(),
        FieldPanel("intro"),
        # A form needs a field to be published; drafts may still have none.
        InlinePanel("form_fields", label="Form fields", min_num=1),
        FieldPanel("submit_label"),
        FieldPanel("thank_you"),
        MultiFieldPanel(
            [
                FieldRowPanel([FieldPanel("to_address"), FieldPanel("subject")]),
            ],
            heading="Email notification",
            help_text="The website sends this email when someone submits the form.",
        ),
    ]
    search_fields = [*Page.search_fields, index.SearchField("intro")]
    api_fields = [
        APIField("intro"),
        APIField("thank_you"),
        APIField("submit_label"),
        APIField("form_fields"),
    ]

    # The frontend renders a single view of the form, so Wagtail's separate
    # "form" and "landing page" preview modes would show the same thing.
    preview_modes = Page.DEFAULT_PREVIEW_MODES

    class Meta:
        verbose_name = "form page"

    def clean(self):
        super().clean()
        # Wagtail's own validator has already rejected malformed addresses;
        # this rejects the forms the website's mailer cannot send to.
        for address in filter(None, (part.strip() for part in self.to_address.split(","))):
            try:
                validate_email(address)
            except ValidationError:
                continue
            try:
                validate_deliverable_email(address)
            except ValidationError as error:
                raise ValidationError({"to_address": error}) from error


class ArticleIndexPage(BasePage):
    seo_page_type = "CollectionPage"

    intro = RichTextField(blank=True, features=RICH_TEXT_FEATURES)

    content_panels = [*Page.content_panels, FieldPanel("intro")]
    search_fields = [*Page.search_fields, index.SearchField("intro")]
    api_fields = [APIField("intro")]

    subpage_types = ["pages.ArticlePage"]

    class Meta:
        verbose_name = "article index page"


class ArticlePage(BasePage):
    seo_og_type = "article"

    date = models.DateField("article date", default=datetime.date.today)
    excerpt = models.TextField(blank=True, help_text="Shown in article listings.")
    image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    author = models.ForeignKey(
        "pages.Person",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="articles",
    )
    body = StreamField(BodyBlock(), blank=True)

    content_panels = [
        *Page.content_panels,
        MultiFieldPanel(
            [FieldPanel("date"), FieldPanel("author"), FieldPanel("image"), FieldPanel("excerpt")],
            heading="Article details",
        ),
        FieldPanel("body"),
    ]
    search_fields = [*Page.search_fields, index.SearchField("excerpt"), index.SearchField("body")]
    api_fields = [
        APIField("date"),
        APIField("excerpt"),
        APIField("image"),
        APIField("author"),
        APIField("body"),
    ]

    parent_page_types = ["pages.ArticleIndexPage"]
    subpage_types = []

    class Meta:
        verbose_name = "article page"

    def get_seo_image(self):
        return self.image

    def get_seo_description_fallback(self):
        return self.excerpt

    def get_structured_data_nodes(self, context):
        """The page's main entity: an Article, linked by @id to its author's Person node."""
        author = None
        if self.author is not None:
            author = jsonld.person(
                id=jsonld.person_id(context.origin, self.author.pk),
                name=self.author.name,
                job_title=self.author.role,
                url=self.author.url,
                image=context.image_object(self.author.image),
            )
        article = jsonld.article(
            context.page_url,
            origin=context.origin,
            headline=self.title,
            description=self.search_description or self.excerpt,
            image=context.image_object(self.image),
            date_published=self.date,
            date_modified=self.last_published_at,
            author=jsonld.ref(author["@id"]) if author else None,
            language=context.language,
        )
        return [article, author] if author else [article]
