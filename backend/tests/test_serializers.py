import hashlib
import json

import pytest
from django.core.files.base import ContentFile
from wagtail.contrib.redirects.models import Redirect
from wagtail.documents import get_document_model

from headless.hashing import canonical_json, content_hash
from headless.serializers.common import focal_point
from headless.serializers.entries import serialize_entry
from headless.serializers.redirects import serialize_redirects, source_path
from headless.serializers.richtext import richtext_segments
from headless.serializers.site import serialize_globals
from pages.models import ArticlePage, FormField, FormPage
from site_settings.models import NavigationSettings, TrackingSettings

from .conftest import add_page, article_setup, make_image, standard_page

pytestmark = pytest.mark.django_db


class TestHashing:
    def test_matches_the_contract_definition(self):
        obj = {"b": "ü", "a": [1, {"z": None}], "hash": "ignored"}
        expected = hashlib.sha256(
            json.dumps(
                {"a": [1, {"z": None}], "b": "ü"},
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode()
        ).hexdigest()
        assert content_hash(obj) == expected
        assert canonical_json({"b": 1, "a": 2}) == '{"a":2,"b":1}'

    def test_serialization_is_stable(self, home):
        index, _article = article_setup(home)
        first = serialize_entry(index.specific)
        second = serialize_entry(index.specific)
        assert first == second
        assert first["hash"] == content_hash(first)


class TestRichText:
    def test_page_links_point_to_final_paths_or_lose_their_href(self, home):
        live = standard_page(home, "Live")
        draft = add_page(home, ArticlePage(title="Draft", slug="draft"), publish=False)
        html = (
            f'<p><a linktype="page" id="{live.pk}">live</a> '
            f'<a linktype="page" id="{draft.pk}">draft</a> '
            '<a linktype="page" id="9999">gone</a> '
            '<a href="https://example.org">external</a> '
            '<a href="mailto:hello@example.com">mail</a></p>'
        )
        [segment] = richtext_segments(html)
        assert segment == {
            "kind": "html",
            "html": '<p><a href="/live/">live</a> <a>draft</a> <a>gone</a> '
            '<a href="https://example.org">external</a> '
            '<a href="mailto:hello@example.com">mail</a></p>',
        }

    def test_document_links_point_to_media_paths(self):
        document = get_document_model().objects.create(
            title="Price list", file=ContentFile(b"x", name="prices.pdf")
        )
        html = f'<p><a linktype="document" id="{document.pk}">prices</a></p>'
        [segment] = richtext_segments(html)
        assert segment["html"] == '<p><a href="/media/documents/prices.pdf">prices</a></p>'

    def test_images_become_segments_without_renditions(self):
        image = make_image("Studio", size=(4000, 2667), description="The studio")
        html = (
            "<p>Before</p>"
            f'<embed embedtype="image" id="{image.pk}" format="left" alt=""/>'
            "<p>After</p>"
            '<embed embedtype="image" id="9999" format="left" alt="missing"/>'
        )
        segments = richtext_segments(html)
        assert segments == [
            {"kind": "html", "html": "<p>Before</p>"},
            {
                "kind": "image",
                "format": "left",
                "image": {
                    "id": image.pk,
                    "src": "/media/original_images/studio.jpg",
                    "width": 4000,
                    "height": 2667,
                    "alt": "The studio",
                    "focal_point": None,
                },
            },
            {"kind": "html", "html": "<p>After</p>"},
        ]
        assert not image.renditions.exists()

    def test_editor_alt_text_wins_over_the_description(self):
        image = make_image("Studio", description="Default")
        [segment] = richtext_segments(
            f'<embed embedtype="image" id="{image.pk}" format="fullwidth" alt="Specific"/>'
        )
        assert segment["image"]["alt"] == "Specific"
        assert segment["format"] == "fullwidth"

    def test_embeds_are_html_segments(self, monkeypatch):
        monkeypatch.setattr(
            "headless.serializers.richtext.embed_to_frontend_html",
            lambda url: f'<div><iframe src="{url}"></iframe></div>',
        )
        segments = richtext_segments(
            '<p>Watch</p><embed embedtype="media" url="https://video.example.com/1"/>'
        )
        assert segments == [
            {
                "kind": "html",
                "html": '<p>Watch</p><div><iframe src="https://video.example.com/1"></iframe></div>',
            }
        ]

    def test_empty_rich_text(self):
        assert richtext_segments("") == []


class TestImages:
    def test_focal_point_is_the_centre_as_fractions(self):
        image = make_image(size=(1000, 500))
        assert focal_point(image) is None
        image.focal_point_x, image.focal_point_y = 420, 175
        image.focal_point_width, image.focal_point_height = 100, 50
        assert focal_point(image) == {"x": 0.42, "y": 0.35}


class TestPages:
    def test_entry_envelope(self, home):
        page = standard_page(home, "About", intro="Hello", search_description="Who we are")
        entry = serialize_entry(page.specific)
        assert entry["id"] == f"page:{page.pk}"
        assert entry["type"] == "pages.StandardPage"
        assert entry["path"] == "/about/"
        assert entry["locale"] == "en"
        assert entry["slug"] == "about"
        assert entry["breadcrumbs"] == [
            {"title": "Home", "path": "/"},
            {"title": "About", "path": "/about/"},
        ]
        assert entry["data"] == {"intro": "Hello", "body": []}
        seo = entry["seo"]
        assert seo["title"] == "About | My website"
        assert seo["description"] == "Who we are"
        assert seo["canonical"] == "https://www.example.com/about/"
        assert seo["jsonld"][1]["itemListElement"][1]["item"] == "https://www.example.com/about/"

    def test_breadcrumbs_skip_ancestors_visitors_cannot_open(self, home):
        hidden = add_page(home, ArticlePage(title="Hidden"), publish=False)
        hidden.slug = "hidden"
        child = standard_page(hidden, "Child")
        entry = serialize_entry(child.specific)
        assert [crumb["path"] for crumb in entry["breadcrumbs"]] == ["/", "/hidden/child/"]

    def test_form_page(self, home):
        page = FormPage(
            title="Contact",
            to_address="a@example.com, b@example.com",
            subject="",
            submit_label="Go",
        )
        page.form_fields = [
            FormField(label="Topic", field_type="radio", choices="One, Two", required=False),
            FormField(label="Notes", field_type="multiline", choices="ignored"),
        ]
        page = add_page(home, page)
        form = serialize_entry(page.specific)["data"]["form"]
        assert form["id"] == page.pk
        assert form["submit_label"] == "Go"
        assert form["notification"] == {
            "to": ["a@example.com", "b@example.com"],
            "subject": "New submission: Contact",
        }
        assert form["fields"][0] == {
            "name": "topic",
            "label": "Topic",
            "type": "radio",
            "required": False,
            "help_text": "",
            "choices": ["One", "Two"],
            "default": "",
        }
        assert form["fields"][1]["choices"] == []

    def test_article_index_lists_live_children_newest_first(self, home):
        index, older = article_setup(home)
        newer = add_page(index, ArticlePage(title="Newer", slug="newer", date="2026-12-05"))
        add_page(index, ArticlePage(title="Draft", slug="draft", date="2026-12-09"), publish=False)

        articles = serialize_entry(index.specific)["data"]["articles"]

        assert [article["id"] for article in articles] == [f"page:{newer.pk}", f"page:{older.pk}"]
        assert articles[0]["path"] == "/journal/newer/"
        assert articles[0]["date"] == "2026-12-05"

    def test_main_image_is_used_for_social_sharing(self, home):
        image = make_image("Cover")
        _index, article = article_setup(home)
        article.image = image
        article.save_revision().publish()
        entry = serialize_entry(ArticlePage.objects.get(pk=article.pk))
        assert entry["seo"]["og"]["image"]["src"] == "/media/original_images/cover.jpg"
        assert entry["seo"]["sitemap"]["images"] == ["/media/original_images/cover.jpg"]

    def test_body_blocks(self, home):
        target = standard_page(home, "Target")
        image = make_image("Photo", description="Desc")
        page = standard_page(
            home,
            "Blocks",
            body=[
                {"type": "heading", "value": {"text": "Title", "level": "3"}},
                {"type": "image", "value": {"image": image.pk, "alt": "Override", "caption": "C"}},
                {
                    "type": "call_to_action",
                    "value": {
                        "heading": "Go",
                        "text": "",
                        "link": {"page": target.pk, "document": None, "url": "", "label": ""},
                    },
                },
                {
                    "type": "call_to_action",
                    "value": {
                        "heading": "Out",
                        "text": "",
                        "link": {
                            "page": None,
                            "document": None,
                            "url": "tel:+123",
                            "label": "Call",
                        },
                    },
                },
                {"type": "quote", "value": {"text": "Q", "attribution": ""}},
                {
                    "type": "gallery",
                    "value": {"images": [{"image": image.pk, "alt": "", "caption": ""}]},
                },
            ],
        )
        body = serialize_entry(page.specific)["data"]["body"]
        values = [block["value"] for block in body]
        assert [block["type"] for block in body] == [
            "heading",
            "image",
            "call_to_action",
            "call_to_action",
            "quote",
            "gallery",
        ]
        assert all(block["id"] for block in body)
        assert values[0] == {"text": "Title", "level": 3}
        assert values[1]["image"]["alt"] == "Override"
        assert values[2]["link"] == {"label": "Target", "href": "/target/", "external": False}
        assert values[3]["link"] == {"label": "Call", "href": "tel:+123", "external": True}
        assert values[5]["images"][0]["image"]["alt"] == "Desc"

        target.unpublish()
        body = serialize_entry(page.specific)["data"]["body"]
        assert body[2]["value"]["link"] is None


class TestGlobals:
    def test_navigation_leaves_out_items_for_pages_that_are_not_live(self, home):
        live = standard_page(home, "Live")
        hidden = standard_page(home, "Hidden")
        hidden.unpublish()
        navigation = NavigationSettings.load()
        navigation.primary = [
            {
                "type": "item",
                "value": {
                    "page": live.pk,
                    "label": "",
                    "children": [
                        {"page": hidden.pk, "label": ""},
                        {"page": None, "url": "https://shop.example.com", "label": "Shop"},
                    ],
                },
            },
            {"type": "item", "value": {"page": hidden.pk, "label": "", "children": []}},
        ]
        navigation.save()

        primary = serialize_globals()["navigation"]["primary"]

        assert primary == [
            {
                "label": "Live",
                "href": "/live/",
                "external": False,
                "children": [
                    {
                        "label": "Shop",
                        "href": "https://shop.example.com",
                        "external": True,
                        "children": [],
                    }
                ],
            }
        ]

    def test_tracking(self, home):
        policy = standard_page(home, "Privacy")
        tracking = TrackingSettings.load()
        tracking.ga4_measurement_id = "G-ABC123"
        tracking.consent_enabled = True
        tracking.consent_policy_page = policy
        tracking.save()

        result = serialize_globals()["tracking"]

        assert result["ga4"] == "G-ABC123"
        assert result["gtm"] is None
        assert result["meta_pixel"] is None
        assert result["consent"]["enabled"] is True
        assert result["consent"]["policy"] == {
            "label": "Privacy",
            "href": "/privacy/",
            "external": False,
        }


class TestRedirects:
    @pytest.mark.parametrize(
        ("old_path", "expected"),
        [
            ("/old-about", "/old-about/"),
            ("/", "/"),
            ("/files/brochure.pdf", "/files/brochure.pdf"),
            ("/search?q=x", None),
        ],
    )
    def test_source_paths(self, old_path, expected):
        assert source_path(old_path) == expected

    def test_items(self, home):
        about = standard_page(home, "About")
        draft = add_page(home, ArticlePage(title="Draft", slug="draft"), publish=False)
        Redirect.objects.create(old_path="/old-about", redirect_page=about, is_permanent=True)
        Redirect.objects.create(
            old_path="/promo", redirect_link="https://partner.example.org/", is_permanent=False
        )
        Redirect.objects.create(old_path="/to-draft", redirect_page=draft)

        items = serialize_redirects()["items"]

        assert items == [
            {"from": "/old-about/", "to": "/about/", "status": 301},
            {"from": "/promo/", "to": "https://partner.example.org/", "status": 302},
        ]
