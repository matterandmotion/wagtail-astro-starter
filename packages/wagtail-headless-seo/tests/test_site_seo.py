from datetime import date, time

from wagtail.models import Site

from tests.conftest import ORIGIN
from wagtail_headless_seo.models import (
    CrawlerSettings,
    OrganizationSettings,
    SeoSettings,
    SiteStatus,
    SiteStatusSettings,
)
from wagtail_headless_seo.robots import STAGING_ROBOTS_TXT
from wagtail_headless_seo.serializers import site_identity, site_seo

SITE_SEO_KEYS = {
    "site_name",
    "default_og_image",
    "twitter_site",
    "verification",
    "jsonld",
    "robots_txt",
    "llms",
    "indexnow_key",
}


def test_defaults_match_contract_example(production):
    assert site_seo() == {
        "site_name": "Example Co",
        "default_og_image": None,
        "twitter_site": None,
        "verification": {"google": None, "bing": None, "facebook": None},
        "jsonld": [
            {
                "@type": "Organization",
                "@id": f"{ORIGIN}/#organization",
                "name": "Example Co",
                "url": f"{ORIGIN}/",
            },
            {
                "@type": "WebSite",
                "@id": f"{ORIGIN}/#website",
                "url": f"{ORIGIN}/",
                "name": "Example Co",
                "inLanguage": "en",
                "publisher": {"@id": f"{ORIGIN}/#organization"},
            },
        ],
        "robots_txt": STAGING_ROBOTS_TXT,
        "llms": {"summary": "", "details": ""},
        "indexnow_key": None,
    }


def test_reading_does_not_create_settings_rows(site):
    site_seo(site)
    site_identity(site)
    assert not SeoSettings.objects.exists()
    assert not SiteStatusSettings.objects.exists()


def test_filled_in_settings(production, site, make_image):
    image = make_image("Share", width=1200, height=630, focal=(600, 315, 100, 100))
    SeoSettings.objects.create(
        site=site,
        default_share_image=image,
        default_description="Design studio in Dhaka.",
        twitter_site="@example",
        google_site_verification="abc123",
        bing_site_verification="DEF456",
        facebook_domain_verification="xyz789",
    )
    CrawlerSettings.objects.create(
        site=site, llms_summary=" A studio. ", llms_details="## Services\n"
    )
    seo = site_seo(site)
    assert set(seo) == SITE_SEO_KEYS
    assert seo["default_og_image"] == {
        "id": image.pk,
        "src": image.file.url,
        "width": 1200,
        "height": 630,
        "alt": "",
        "focal_point": {"x": 0.5, "y": 0.5},
    }
    assert seo["twitter_site"] == "@example"
    assert seo["verification"] == {
        "google": "abc123",
        "bing": "DEF456",
        "facebook": "xyz789",
    }
    assert seo["llms"] == {"summary": "A studio.", "details": "## Services"}
    website = seo["jsonld"][1]
    assert website["description"] == "Design studio in Dhaka."
    organization = seo["jsonld"][0]
    assert organization["image"]["url"] == f"{ORIGIN}{image.file.url}"


def test_indexnow_key_only_when_live(production, site):
    status = SiteStatusSettings.objects.get(site=site)
    status.indexnow_key = "a" * 32
    status.save()
    assert site_seo(site)["indexnow_key"] is None

    status.status = SiteStatus.LIVE
    status.save()
    seo = site_seo(site)
    assert seo["indexnow_key"] == "a" * 32
    assert seo["robots_txt"].endswith(f"Sitemap: {ORIGIN}/sitemap.xml\n")


def test_local_business_organization(production, site, make_image):
    logo = make_image("Logo", width=512, height=512)
    OrganizationSettings.objects.create(
        site=site,
        schema_type="ProfessionalService",
        name="Example Studio",
        legal_name="Example Studio Ltd.",
        alternate_name="ES",
        description="Interior design.",
        logo=logo,
        founding_date=date(2010, 5, 1),
        email="hello@example.com",
        telephone="+12025550123",
        street_address="House 1, Road 2",
        address_locality="Dhaka",
        postal_code="1212",
        address_country="BD",
        latitude="23.780887",
        longitude="90.419533",
        opening_hours=[
            (
                "hours",
                {
                    "days": ["Sunday", "Monday"],
                    "opens": time(9, 0),
                    "closes": time(18, 30),
                },
            )
        ],
        price_range="$$",
        same_as="https://instagram.com/example\n\nhttps://www.linkedin.com/company/example\n",
    )
    organization = site_seo(site)["jsonld"][0]
    logo_url = f"{ORIGIN}{logo.file.url}"
    assert organization == {
        "@type": "ProfessionalService",
        "@id": f"{ORIGIN}/#organization",
        "name": "Example Studio",
        "url": f"{ORIGIN}/",
        "legalName": "Example Studio Ltd.",
        "alternateName": "ES",
        "description": "Interior design.",
        "logo": {
            "@type": "ImageObject",
            "url": logo_url,
            "contentUrl": logo_url,
            "width": 512,
            "height": 512,
        },
        "image": {
            "@type": "ImageObject",
            "url": logo_url,
            "contentUrl": logo_url,
            "width": 512,
            "height": 512,
        },
        "email": "hello@example.com",
        "telephone": "+12025550123",
        "address": {
            "@type": "PostalAddress",
            "streetAddress": "House 1, Road 2",
            "addressLocality": "Dhaka",
            "postalCode": "1212",
            "addressCountry": "BD",
        },
        "foundingDate": "2010-05-01",
        "sameAs": [
            "https://instagram.com/example",
            "https://www.linkedin.com/company/example",
        ],
        "geo": {
            "@type": "GeoCoordinates",
            "latitude": 23.780887,
            "longitude": 90.419533,
        },
        "openingHoursSpecification": [
            {
                "@type": "OpeningHoursSpecification",
                "dayOfWeek": ["Sunday", "Monday"],
                "opens": "09:00",
                "closes": "18:30",
            }
        ],
        "priceRange": "$$",
    }


def test_plain_organization_omits_local_business_properties(production, site):
    OrganizationSettings.objects.create(
        site=site,
        schema_type="NGO",
        latitude="23.78",
        longitude="90.41",
        price_range="$$",
    )
    organization = site_seo(site)["jsonld"][0]
    assert organization["@type"] == "NGO"
    assert not {"geo", "openingHoursSpecification", "priceRange"} & set(organization)


def test_site_identity(production, site):
    assert site_identity() == {
        "name": "Example Co",
        "status": "staging",
        "production_url": ORIGIN,
        "language": "en",
    }
    SiteStatusSettings.objects.filter(site=site).update(status=SiteStatus.LIVE)
    assert site_identity(site)["status"] == "live"


def test_site_identity_falls_back_to_hostname(site):
    Site.objects.filter(pk=site.pk).update(site_name="")
    identity = site_identity(Site.objects.get(pk=site.pk))
    assert identity["name"] == "cms.example.com"
    assert identity["production_url"] == "https://cms.example.com"
