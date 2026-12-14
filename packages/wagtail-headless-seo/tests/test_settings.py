import pytest
from django.core.exceptions import ValidationError

from tests.conftest import ORIGIN
from wagtail_headless_seo.models import (
    CrawlerSettings,
    OrganizationSettings,
    SeoSettings,
    SiteStatus,
    SiteStatusSettings,
)
from wagtail_headless_seo.validators import render_title_template


def errors_for(instance):
    with pytest.raises(ValidationError) as excinfo:
        instance.full_clean()
    return excinfo.value.message_dict


# Site status


@pytest.mark.parametrize(
    "url",
    [
        "http://www.example.com",
        "https://www.example.com/blog",
        "https://www.example.com/?a=1",
        "https://www.example.com/#top",
        "https://user:pass@www.example.com",
        "www.example.com",
        "https://www.example.com:65536",
    ],
)
def test_production_url_must_be_an_https_origin(site, url):
    status = SiteStatusSettings(site=site, production_url=url)
    assert "production_url" in errors_for(status)


def test_production_url_is_normalized(site):
    status = SiteStatusSettings(site=site, production_url="HTTPS://WWW.Example.com/")
    status.full_clean()
    status.save()
    assert status.production_url == ORIGIN


def test_going_live_requires_production_url(site):
    status = SiteStatusSettings(site=site, status=SiteStatus.LIVE)
    assert "production_url" in errors_for(status)


def test_indexnow_key_is_generated_once_when_live(site):
    status = SiteStatusSettings.objects.create(site=site, production_url=ORIGIN)
    assert status.indexnow_key == ""
    status.status = SiteStatus.LIVE
    status.save()
    key = status.indexnow_key
    assert len(key) == 32
    assert all(char in "0123456789abcdef" for char in key)

    status.status = SiteStatus.STAGING
    status.save()
    status.status = SiteStatus.LIVE
    status.save()
    assert status.indexnow_key == key


# Search & social


@pytest.mark.parametrize(
    ("template", "valid"),
    [
        ("{page_title} | {site_name}", True),
        ("{page_title}", True),
        ("{site_name}", False),
        ("{page_title} | {site}", False),
        ("{page_title} {", False),
        ("{page_title} }", False),
        ("{page_title.__class__}", False),
        ("{page_title!r}", False),
    ],
)
def test_title_template_validation(site, template, valid):
    settings = SeoSettings(site=site, title_template=template)
    if valid:
        settings.full_clean()
    else:
        assert "title_template" in errors_for(settings)


def test_home_title_template_may_omit_page_title(site):
    SeoSettings(site=site, home_title_template="{site_name}: studio").full_clean()


def test_render_title_template_does_not_expand_values():
    assert (
        render_title_template(
            "{page_title} | {site_name}", page_title="{site_name}", site_name="Co"
        )
        == "{site_name} | Co"
    )


def test_twitter_handle_is_normalized(site):
    settings = SeoSettings(site=site, twitter_site="example_co")
    settings.full_clean()
    assert settings.twitter_site == "@example_co"
    settings.twitter_site = "not a handle"
    assert "twitter_site" in errors_for(settings)


def test_verification_code_rejects_meta_tags(site):
    settings = SeoSettings(
        site=site,
        google_site_verification='<meta name="google-site-verification" content="x">',
    )
    assert "google_site_verification" in errors_for(settings)


# Organization


def test_telephone_is_normalized_to_e164(site):
    organization = OrganizationSettings(site=site, telephone="+1 (202) 555-0123")
    organization.full_clean()
    assert organization.telephone == "+12025550123"


@pytest.mark.parametrize("telephone", ["2025550123", "+0123456789", "+1 202 abc"])
def test_telephone_must_be_international(site, telephone):
    organization = OrganizationSettings(site=site, telephone=telephone)
    assert "telephone" in errors_for(organization)


def test_country_code(site):
    organization = OrganizationSettings(site=site, address_country="bd")
    organization.full_clean()
    assert organization.address_country == "BD"
    organization.address_country = "XX"
    assert "address_country" in errors_for(organization)


def test_coordinates_come_in_pairs_and_ranges(site):
    organization = OrganizationSettings(site=site, latitude="23.78")
    assert "longitude" in errors_for(organization)
    organization = OrganizationSettings(site=site, latitude="91", longitude="0")
    assert "latitude" in errors_for(organization)


def test_profile_urls_one_per_line(site):
    organization = OrganizationSettings(
        site=site, same_as="https://instagram.com/example\nnot a url"
    )
    assert "same_as" in errors_for(organization)


def test_local_business_types():
    assert OrganizationSettings(schema_type="Restaurant").is_local_business
    assert not OrganizationSettings(schema_type="Corporation").is_local_business


# AI & crawlers


def test_extra_disallow_paths(site):
    crawlers = CrawlerSettings(site=site, extra_disallow="/ok/\nnot-a-path")
    assert "extra_disallow" in errors_for(crawlers)
    crawlers.extra_disallow = " /a/ \n\n/b/"
    crawlers.full_clean()
    assert crawlers.extra_disallow_paths == ["/a/", "/b/"]
