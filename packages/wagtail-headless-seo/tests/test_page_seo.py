from datetime import date, datetime, timezone

import pytest
from django.core.exceptions import ValidationError
from django.test import override_settings
from wagtail.models import Page

from tests.conftest import ORIGIN, add_page
from tests.testapp.models import (
    ArticlePage,
    ContactPage,
    FaqPage,
    Person,
    PlainPage,
    StandardPage,
)
from wagtail_headless_seo.models import SeoSettings
from wagtail_headless_seo.serializers import breadcrumbs, page_seo
from wagtail_headless_seo.validators import validate_canonical_url

PAGE_SEO_KEYS = {
    "title",
    "description",
    "canonical",
    "robots",
    "og",
    "jsonld",
    "sitemap",
    "llms",
}


@pytest.fixture
def about(home, production):
    page = add_page(
        home,
        StandardPage(
            title="About us",
            slug="about",
            search_description="Who we are and how we work.",
        ),
    )
    page.last_published_at = datetime(2026, 12, 10, 12, 30, tzinfo=timezone.utc)
    page.first_published_at = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    page.save(update_fields=["last_published_at", "first_published_at"])
    return page


def test_matches_contract_example(about):
    assert page_seo(about) == {
        "title": "About us | Example Co",
        "description": "Who we are and how we work.",
        "canonical": "https://www.example.com/about/",
        "robots": {"index": True, "follow": True},
        "og": {
            "type": "website",
            "title": "About us",
            "description": "Who we are and how we work.",
            "image": None,
        },
        "jsonld": [
            {
                "@type": "WebPage",
                "@id": "https://www.example.com/about/#webpage",
                "url": "https://www.example.com/about/",
                "name": "About us",
                "description": "Who we are and how we work.",
                "inLanguage": "en",
                "isPartOf": {"@id": "https://www.example.com/#website"},
                "datePublished": "2026-12-01T09:00:00Z",
                "dateModified": "2026-12-10T12:30:00Z",
                "breadcrumb": {"@id": "https://www.example.com/about/#breadcrumb"},
            },
            {
                "@type": "BreadcrumbList",
                "@id": "https://www.example.com/about/#breadcrumb",
                "itemListElement": [
                    {
                        "@type": "ListItem",
                        "position": 1,
                        "name": "Home",
                        "item": "https://www.example.com/",
                    },
                    {
                        "@type": "ListItem",
                        "position": 2,
                        "name": "About us",
                        "item": "https://www.example.com/about/",
                    },
                ],
            },
        ],
        "sitemap": {
            "include": True,
            "lastmod": "2026-12-10T12:30:00Z",
            "images": [],
        },
        "llms": {"include": True},
    }


def test_title_template_and_seo_title(about, site):
    SeoSettings.objects.create(site=site, title_template="{site_name} – {page_title}")
    assert page_seo(about)["title"] == "Example Co – About us"

    about.seo_title = "  About Example Co, a design studio  "
    assert page_seo(about)["title"] == "About Example Co, a design studio"


def test_title_with_braces_is_not_treated_as_template(about):
    about.title = "Pricing {site_name}"
    assert page_seo(about)["title"] == "Pricing {site_name} | Example Co"


def test_home_page_title_is_the_site_name_unless_it_has_a_template(home, site):
    assert page_seo(home)["title"] == "Example Co"
    SeoSettings.objects.create(site=site, home_title_template="{site_name}: studio")
    assert page_seo(home)["title"] == "Example Co: studio"


def test_description_fallbacks(about, site):
    about.search_description = ""
    about.intro = "Intro from the page."
    assert page_seo(about)["description"] == "Intro from the page."

    about.intro = ""
    assert page_seo(about)["description"] == ""

    SeoSettings.objects.create(site=site, default_description="Site default.")
    assert page_seo(about)["description"] == "Site default."


def test_social_fields_fall_back(about):
    about.seo_title = "SEO title"
    og = page_seo(about)["og"]
    assert og["title"] == "SEO title"
    assert og["description"] == "Who we are and how we work."

    about.social_title = "Social title"
    about.social_description = "Social text."
    og = page_seo(about)["og"]
    assert (og["title"], og["description"]) == ("Social title", "Social text.")


def test_og_image_fallback_chain(about, site, make_image):
    default = make_image("Default")
    main = make_image("Main", description="The studio")
    social = make_image("Social")
    SeoSettings.objects.create(site=site, default_share_image=default)

    assert page_seo(about)["og"]["image"]["id"] == default.pk
    about.image = main
    image = page_seo(about)["og"]["image"]
    assert (image["id"], image["alt"]) == (main.pk, "The studio")
    about.social_image = social
    assert page_seo(about)["og"]["image"]["id"] == social.pk


def test_main_image_in_jsonld_is_absolute(about, make_image):
    about.image = make_image("Main", width=1200, height=800)
    node = page_seo(about)["jsonld"][0]
    assert node["primaryImageOfPage"] == {
        "@type": "ImageObject",
        "url": f"{ORIGIN}{about.image.file.url}",
        "contentUrl": f"{ORIGIN}{about.image.file.url}",
        "width": 1200,
        "height": 800,
    }


def test_page_node_image_is_never_one_the_page_does_not_show(about, site, make_image):
    SeoSettings.objects.create(site=site, default_share_image=make_image("Default"))
    about.social_image = make_image("Social")
    seo = page_seo(about)
    assert seo["og"]["image"]["id"] == about.social_image.pk
    assert "primaryImageOfPage" not in seo["jsonld"][0]


def test_canonical_override(about):
    about.canonical_url = "/other/"
    seo = page_seo(about)
    assert seo["canonical"] == f"{ORIGIN}/other/"
    assert seo["robots"] == {"index": True, "follow": True}
    assert seo["sitemap"]["include"] is False
    assert seo["llms"]["include"] is False

    about.canonical_url = "https://partner.example.org/original/"
    assert page_seo(about)["canonical"] == "https://partner.example.org/original/"

    about.canonical_url = "/about/"
    assert page_seo(about)["sitemap"]["include"] is True


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("/other/", True),
        ("https://partner.example.org:65535/", True),
        ("/a b/", False),
        ("ftp://partner.example.org/", False),
        # Django's URLValidator allows five-digit ports; browsers stop at 65535.
        ("https://partner.example.org:65536/", False),
    ],
)
def test_canonical_url_validation(value, valid):
    if valid:
        validate_canonical_url(value)
    else:
        with pytest.raises(ValidationError):
            validate_canonical_url(value)


def test_noindex_page(about):
    about.robots_index = False
    about.robots_follow = False
    seo = page_seo(about)
    assert seo["robots"] == {"index": False, "follow": False}
    assert seo["sitemap"]["include"] is False
    assert seo["llms"]["include"] is False


def test_sitemap_images_are_unique_paths(about, make_image):
    image = make_image("Main")
    about.image = image
    about.social_image = image
    assert page_seo(about)["sitemap"]["images"] == [image.file.url]
    about.social_image = make_image("Social")
    assert page_seo(about)["sitemap"]["images"] == [
        about.social_image.file.url,
        image.file.url,
    ]


def test_home_page_nodes(home, production):
    nodes = page_seo(home)["jsonld"]
    assert len(nodes) == 1
    assert nodes[0]["@id"] == f"{ORIGIN}/#webpage"
    assert nodes[0]["about"] == {"@id": f"{ORIGIN}/#organization"}
    assert "breadcrumb" not in nodes[0]


def test_custom_page_type(home, production):
    page = add_page(home, ContactPage(title="Contact", slug="contact"))
    assert page_seo(page)["jsonld"][0]["@type"] == "ContactPage"


def test_breadcrumbs_skip_ancestors_that_are_not_live(home, production):
    section = add_page(home, StandardPage(title="Services", slug="services"))
    draft = add_page(section, StandardPage(title="Draft", slug="draft"), publish=False)
    leaf = add_page(draft, StandardPage(title="Leaf", slug="leaf"))
    assert breadcrumbs(leaf) == [
        {"title": "Home", "path": "/"},
        {"title": "Services", "path": "/services/"},
        {"title": "Leaf", "path": "/services/draft/leaf/"},
    ]
    items = page_seo(leaf)["jsonld"][1]["itemListElement"]
    assert [item["item"] for item in items] == [
        f"{ORIGIN}/",
        f"{ORIGIN}/services/",
        f"{ORIGIN}/services/draft/leaf/",
    ]


def test_faq_items_make_the_page_an_faq_page(home, production):
    page = add_page(
        home,
        FaqPage(
            title="Questions",
            slug="questions",
            questions=[
                ("question", {"question": "Do you ship?", "answer": "Yes."}),
                ("question", {"question": "Incomplete", "answer": ""}),
            ],
        ),
    )
    node = page_seo(page)["jsonld"][0]
    assert node["@type"] == "FAQPage"
    assert node["mainEntity"] == [
        {
            "@type": "Question",
            "name": "Do you ship?",
            "acceptedAnswer": {"@type": "Answer", "text": "Yes."},
        }
    ]


def test_faq_items_keep_a_specific_page_type(home, production, monkeypatch):
    page = add_page(home, ContactPage(title="Contact", slug="contact"))
    monkeypatch.setattr(ContactPage, "get_faq_items", lambda self: [("Q?", "A.")])
    assert page_seo(page)["jsonld"][0]["@type"] == ["ContactPage", "FAQPage"]


def test_article_adds_linked_article_and_person(home, production, make_image):
    author = Person.objects.create(name="Nadia Rahman", role="Principal")
    page = add_page(
        home,
        ArticlePage(
            title="New studio",
            slug="new-studio",
            date=date(2026, 11, 30),
            author=author,
            image=make_image("Studio"),
        ),
    )
    seo = page_seo(page)
    assert seo["og"]["type"] == "article"
    webpage, _breadcrumb, article, person = seo["jsonld"]
    page_url = f"{ORIGIN}/new-studio/"
    assert article["@id"] == f"{page_url}#article"
    assert article["mainEntityOfPage"] == {"@id": webpage["@id"]}
    assert article["publisher"] == {"@id": f"{ORIGIN}/#organization"}
    assert article["datePublished"] == "2026-11-30"
    assert article["author"] == {"@id": person["@id"]}
    assert article["image"]["url"] == f"{ORIGIN}{page.image.file.url}"
    assert person == {
        "@type": "Person",
        "@id": f"{ORIGIN}/#/person/{author.pk}",
        "name": "Nadia Rahman",
        "jobTitle": "Principal",
        "worksFor": {"@id": f"{ORIGIN}/#organization"},
    }


def test_page_without_mixin(home, production):
    page = add_page(home, PlainPage(title="Plain", slug="plain"))
    seo = page_seo(Page.objects.get(pk=page.pk))
    assert seo["title"] == "Plain | Example Co"
    assert seo["robots"] == {"index": True, "follow": True}
    assert seo["og"]["image"] is None
    assert seo["sitemap"]["images"] == []


def test_generic_page_is_made_specific(about):
    assert page_seo(Page.objects.get(pk=about.pk))["description"] == (
        "Who we are and how we work."
    )


def test_unsaved_preview_page(home, production):
    page = StandardPage(title="Draft", slug="draft", locale=home.locale)
    page.depth = home.depth + 1
    page.path = page._get_path(home.path, page.depth, 1)
    seo = page_seo(page)
    assert seo["canonical"] == f"{ORIGIN}/draft/"
    assert seo["sitemap"]["lastmod"] is None


def test_origin_falls_back_to_site_root_url(home):
    assert page_seo(home)["canonical"] == "https://cms.example.com/"


def test_page_outside_the_site_is_rejected(home, production, site):
    root = Page.objects.get(depth=1)
    other = add_page(root, StandardPage(title="Elsewhere", slug="elsewhere"))
    with pytest.raises(ValueError, match="not part of the site"):
        page_seo(other, site=site)


def _image_with_alt(image, *, alt=None):
    return {"src": f"/custom/{image.pk}", "width": 1, "height": 1, "alt": alt or ""}


def _prefixed_path(page, site):
    return "/en" + page.url_path[len(site.root_page.url_path) - 1 :]


def test_custom_image_serializer_and_path_resolver(about, make_image):
    about.image = make_image("Main")
    with override_settings(
        WAGTAIL_HEADLESS_SEO={
            "IMAGE_SERIALIZER": "tests.test_page_seo._image_with_alt",
            "PAGE_PATH_RESOLVER": _prefixed_path,
        }
    ):
        seo = page_seo(about)
    assert seo["og"]["image"]["src"] == f"/custom/{about.image.pk}"
    assert seo["canonical"] == f"{ORIGIN}/en/about/"
    assert seo["sitemap"]["images"] == [f"/custom/{about.image.pk}"]


def test_output_has_exactly_the_contract_keys(about):
    seo = page_seo(about)
    assert set(seo) == PAGE_SEO_KEYS
    assert set(seo["robots"]) == {"index", "follow"}
    assert set(seo["og"]) == {"type", "title", "description", "image"}
    assert set(seo["sitemap"]) == {"include", "lastmod", "images"}
    assert set(seo["llms"]) == {"include"}
