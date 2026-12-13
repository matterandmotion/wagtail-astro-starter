from datetime import date, datetime, time, timedelta, timezone

from wagtail_headless_seo import jsonld

ORIGIN = "https://www.example.com"
PAGE = f"{ORIGIN}/journal/new-studio/"


def test_compact_drops_empty_values_recursively():
    assert jsonld.compact(
        {
            "@type": "Thing",
            "name": "",
            "description": None,
            "sameAs": [],
            "keywords": ["", None, "kept"],
            "address": {"@type": "PostalAddress", "streetAddress": ""},
            "parent": {"@id": f"{ORIGIN}/#organization"},
            "position": 0,
            "isAccessibleForFree": False,
            "nested": [{"@type": "Thing"}, {"@type": "Thing", "name": "x"}],
        }
    ) == {
        "@type": "Thing",
        "keywords": ["kept"],
        "parent": {"@id": f"{ORIGIN}/#organization"},
        "position": 0,
        "isAccessibleForFree": False,
        "nested": [{"@type": "Thing", "name": "x"}],
    }


def test_ids_link_site_and_page_nodes():
    organization = jsonld.organization(ORIGIN, name="Example Co")
    website = jsonld.website(ORIGIN, name="Example Co")
    webpage = jsonld.webpage(PAGE, origin=ORIGIN, name="New studio")
    breadcrumb = jsonld.breadcrumb_list(PAGE, [("Home", f"{ORIGIN}/")])

    assert organization["@id"] == f"{ORIGIN}/#organization"
    assert website["publisher"] == {"@id": organization["@id"]}
    assert webpage["@id"] == f"{PAGE}#webpage"
    assert webpage["isPartOf"] == {"@id": website["@id"]}
    assert webpage["breadcrumb"] == {"@id": breadcrumb["@id"]}
    assert breadcrumb["@id"] == f"{PAGE}#breadcrumb"


def test_webpage_without_breadcrumb_or_optional_values():
    assert jsonld.webpage(PAGE, origin=ORIGIN, name="Page", breadcrumb=False) == {
        "@type": "WebPage",
        "@id": f"{PAGE}#webpage",
        "url": PAGE,
        "name": "Page",
        "isPartOf": {"@id": f"{ORIGIN}/#website"},
    }


def test_dates_are_iso_8601_utc():
    dhaka = timezone(timedelta(hours=6))
    assert (
        jsonld.iso_datetime(datetime(2026, 12, 10, 18, 30, 15, 999, tzinfo=dhaka))
        == "2026-12-10T12:30:15Z"
    )
    assert jsonld.iso_datetime(date(2026, 11, 30)) == "2026-11-30"
    assert jsonld.iso_datetime(None) is None


def test_article_and_person():
    author = jsonld.person(
        id=jsonld.person_id(ORIGIN, 2),
        name="Nadia Rahman",
        url="",
        same_as=["https://www.linkedin.com/in/example"],
    )
    article = jsonld.article(
        PAGE,
        origin=ORIGIN,
        headline="New studio",
        type="BlogPosting",
        date_published=date(2026, 11, 30),
        author=jsonld.ref(author["@id"]),
    )
    assert author == {
        "@type": "Person",
        "@id": f"{ORIGIN}/#/person/2",
        "name": "Nadia Rahman",
        "sameAs": ["https://www.linkedin.com/in/example"],
    }
    assert article == {
        "@type": "BlogPosting",
        "@id": f"{PAGE}#article",
        "headline": "New studio",
        "datePublished": "2026-11-30",
        "author": {"@id": author["@id"]},
        "publisher": {"@id": f"{ORIGIN}/#organization"},
        "mainEntityOfPage": {"@id": f"{PAGE}#webpage"},
    }


def test_faq_page_skips_incomplete_items():
    node = jsonld.faq_page(
        PAGE, [("Q1?", "A1."), ("", "orphan"), ("Q2?", "")], origin=ORIGIN
    )
    assert node["@type"] == "FAQPage"
    assert node["@id"] == f"{PAGE}#faq"
    assert [question["name"] for question in node["mainEntity"]] == ["Q1?"]


def test_local_business_helpers():
    assert jsonld.geo_coordinates(None, 90.4) is None
    assert jsonld.opening_hours_specification(["Friday"], time(10, 0), time(2, 0)) == {
        "@type": "OpeningHoursSpecification",
        "dayOfWeek": ["Friday"],
        "opens": "10:00",
        "closes": "02:00",
    }
    assert jsonld.postal_address() is None
    assert jsonld.image_object("") is None
