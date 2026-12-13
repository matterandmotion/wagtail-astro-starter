"""Type-specific `data` for each page model.

Adding a page type means adding a PageSerializer here; a system check
(headless.checks) fails when a page model has none.
"""

from wagtail.contrib.forms.forms import FormBuilder
from wagtail.models import Page

from headless.paths import page_path, site_root
from pages.models import ArticleIndexPage, ArticlePage, FormPage, HomePage, StandardPage

from .blocks import stream_blocks
from .common import image_obj, iso_date
from .richtext import richtext_segments

CHOICE_FIELD_TYPES = {"checkboxes", "dropdown", "multiselect", "radio"}


def person_obj(person) -> dict | None:
    if person is None:
        return None
    return {
        "id": person.pk,
        "name": person.name,
        "role": person.role,
        "image": image_obj(person.image),
        "url": person.url or None,
    }


class PageSerializer:
    def data(self, page) -> dict:
        raise NotImplementedError

    def embedded_in(self, page) -> list[Page]:
        """Pages whose own payload includes data from this page (e.g. listings)."""
        return []


class HomePageSerializer(PageSerializer):
    def data(self, page):
        return {
            "hero": {
                "heading": page.hero_heading,
                "text": page.hero_text,
                "image": image_obj(page.hero_image),
            },
            "body": stream_blocks(page.body),
        }


class StandardPageSerializer(PageSerializer):
    def data(self, page):
        return {"intro": page.intro, "body": stream_blocks(page.body)}


class FormPageSerializer(PageSerializer):
    def data(self, page):
        fields = list(page.get_form_fields())
        builder = FormBuilder(fields)
        return {
            "intro": richtext_segments(page.intro),
            "thank_you": richtext_segments(page.thank_you),
            "form": {
                # Unsaved pages (previews of new pages) have no id yet.
                "id": page.pk or 0,
                "submit_label": page.submit_label,
                "fields": [self._field(builder, field) for field in fields],
                "notification": {
                    "to": [
                        address.strip() for address in page.to_address.split(",") if address.strip()
                    ],
                    "subject": page.subject or f"New submission: {page.title}",
                },
            },
        }

    def _field(self, builder, field):
        choices = []
        if field.field_type in CHOICE_FIELD_TYPES:
            choices = [value for value, _label in builder.get_formatted_field_choices(field)]
        return {
            # Fields added in an unsaved preview have no stored clean name yet.
            "name": field.clean_name or field.get_field_clean_name(),
            "label": field.label,
            "type": field.field_type,
            "required": field.required,
            "help_text": field.help_text,
            "choices": choices,
            "default": field.default_value,
        }


class ArticleIndexPageSerializer(PageSerializer):
    def data(self, page):
        articles = (
            ArticlePage.objects.live()
            .public()
            .child_of(page)
            .select_related("image", "author", "author__image")
            .order_by("-date", "-first_published_at", "-pk")
        )
        root = site_root()
        summaries = (self._summary(article, root) for article in articles)
        return {
            "intro": richtext_segments(page.intro),
            "articles": [summary for summary in summaries if summary is not None],
        }

    def _summary(self, article, root):
        path = page_path(article, root)
        if path is None:
            return None
        return {
            "id": f"page:{article.pk}",
            "title": article.title,
            "path": path,
            "date": iso_date(article.date),
            "excerpt": article.excerpt,
            "image": image_obj(article.image),
            "author": person_obj(article.author),
        }


class ArticlePageSerializer(PageSerializer):
    def data(self, page):
        return {
            "date": iso_date(page.date),
            "excerpt": page.excerpt,
            "image": image_obj(page.image),
            "author": person_obj(page.author),
            "body": stream_blocks(page.body),
        }

    def embedded_in(self, page):
        # The parent index lists every article's summary.
        parent = page.get_parent()
        return [parent] if parent is not None else []


PAGE_SERIALIZERS: dict[type[Page], PageSerializer] = {
    HomePage: HomePageSerializer(),
    StandardPage: StandardPageSerializer(),
    FormPage: FormPageSerializer(),
    ArticleIndexPage: ArticleIndexPageSerializer(),
    ArticlePage: ArticlePageSerializer(),
}


def serializer_for(page) -> PageSerializer:
    return PAGE_SERIALIZERS[type(page)]
