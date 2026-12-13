from django.db import models
from wagtail import blocks
from wagtail.fields import StreamField
from wagtail.models import Page

from wagtail_headless_seo import jsonld
from wagtail_headless_seo.models import SeoMixin


class HomePage(SeoMixin, Page):
    promote_panels = SeoMixin.seo_panels


class StandardPage(SeoMixin, Page):
    intro = models.TextField(blank=True)
    image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    promote_panels = SeoMixin.seo_panels

    def get_seo_image(self):
        return self.image

    def get_seo_description_fallback(self):
        return self.intro


class ContactPage(SeoMixin, Page):
    seo_page_type = "ContactPage"


class FaqPage(SeoMixin, Page):
    questions = StreamField(
        [
            (
                "question",
                blocks.StructBlock(
                    [("question", blocks.CharBlock()), ("answer", blocks.TextBlock())]
                ),
            )
        ],
        blank=True,
    )

    def get_faq_items(self):
        return [
            (item.value["question"], item.value["answer"]) for item in self.questions
        ]


class Person(models.Model):
    name = models.CharField(max_length=255)
    role = models.CharField(max_length=255, blank=True)
    url = models.URLField(blank=True)

    def __str__(self):
        return self.name


class ArticlePage(SeoMixin, Page):
    seo_og_type = "article"

    date = models.DateField(null=True, blank=True)
    image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    author = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    def get_seo_image(self):
        return self.image

    def get_structured_data_nodes(self, context):
        nodes = []
        author = None
        if self.author:
            author = jsonld.person(
                id=jsonld.person_id(context.origin, self.author.pk),
                name=self.author.name,
                job_title=self.author.role,
                url=self.author.url,
                works_for=jsonld.ref(context.organization_id),
            )
        nodes.append(
            jsonld.article(
                context.page_url,
                origin=context.origin,
                headline=self.title,
                image=context.image_object(self.image),
                date_published=self.date,
                date_modified=self.last_published_at,
                author=jsonld.ref(author["@id"]) if author else None,
                language=context.language,
            )
        )
        if author:
            nodes.append(author)
        return nodes


class PlainPage(Page):
    """A page type without SeoMixin, which page_seo() must still handle."""
