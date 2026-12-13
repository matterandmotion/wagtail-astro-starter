"""SEO data from wagtail-headless-seo, wired into the payloads and the admin."""

import pytest
from wagtail_headless_seo.models import (
    OrganizationSettings,
    SeoSettings,
    SiteStatus,
    SiteStatusSettings,
)

from headless.serializers.entries import serialize_entry
from headless.serializers.site import serialize_globals
from pages.models import ArticlePage, FormPage, Person
from site_settings.models import TrackingSettings

from .conftest import add_page, article_setup, make_image, standard_page

pytestmark = pytest.mark.django_db


def node(seo, type_):
    [found] = [item for item in seo["jsonld"] if item["@type"] == type_]
    return found


def body_with_images(*, block_image, gallery_images, inline_image):
    inline = f'<embed embedtype="image" id="{inline_image.pk}" format="left" alt=""/>'
    return [
        {"type": "paragraph", "value": {"content": f"<p>Intro</p>{inline}"}},
        {"type": "image", "value": {"image": block_image.pk, "alt": "", "caption": ""}},
        {
            "type": "gallery",
            "value": {
                "images": [
                    {"image": image.pk, "alt": "", "caption": ""} for image in gallery_images
                ]
            },
        },
    ]


class TestPageSeo:
    def test_every_page_type_has_the_seo_promote_tab(self, home, admin_client):
        index, article = article_setup(home)
        standard = standard_page(home, "About")
        contact = add_page(home, FormPage(title="Contact", slug="contact"))
        for page in (home, standard, contact, index, article):
            content = admin_client.get(f"/admin/pages/{page.pk}/edit/").content.decode()
            assert "For search engines" in content
            assert "For social media" in content
            assert "Show in menus" not in content  # menus come from the navigation settings

    def test_home_page_shares_its_hero_image_as_a_media_path(self, home):
        hero = make_image("Hero", description="Our studio")
        home.hero_image = hero
        home.save_revision().publish()

        seo = serialize_entry(home.specific)["seo"]

        assert seo["title"] == "My website"  # no home title template: the site name alone
        assert seo["canonical"] == "https://www.example.com/"
        assert seo["og"]["image"] == {
            "id": hero.pk,
            "src": "/media/original_images/hero.jpg",
            "width": 1200,
            "height": 800,
            "alt": "Our studio",
            "focal_point": None,
        }
        webpage = node(seo, "WebPage")
        assert webpage["about"] == {"@id": "https://www.example.com/#organization"}
        assert webpage["primaryImageOfPage"]["url"] == (
            "https://www.example.com/media/original_images/hero.jpg"
        )

    def test_page_types(self, home):
        contact = add_page(home, FormPage(title="Contact", slug="contact"))
        index, _article = article_setup(home)

        assert serialize_entry(contact.specific)["seo"]["jsonld"][0]["@type"] == "ContactPage"
        assert serialize_entry(index.specific)["seo"]["jsonld"][0]["@type"] == "CollectionPage"

    def test_article_has_article_and_author_nodes_linked_by_id(self, home):
        portrait = make_image("Portrait")
        cover = make_image("Cover")
        author = Person.objects.create(
            name="Ada", role="Director", url="https://example.org/ada/", image=portrait
        )
        _index, article = article_setup(home)
        article.author, article.image = author, cover
        article.save_revision().publish()

        seo = serialize_entry(ArticlePage.objects.get(pk=article.pk))["seo"]

        url = "https://www.example.com/journal/first-post/"
        assert seo["og"]["type"] == "article"
        assert seo["description"] == "Hello"  # the excerpt
        assert [item["@type"] for item in seo["jsonld"]] == [
            "WebPage",
            "BreadcrumbList",
            "Article",
            "Person",
        ]
        person = node(seo, "Person")
        assert person == {
            "@type": "Person",
            "@id": f"https://www.example.com/#/person/{author.pk}",
            "name": "Ada",
            "url": "https://example.org/ada/",
            "image": person["image"],
            "jobTitle": "Director",
        }
        assert person["image"]["url"].endswith("/media/original_images/portrait.jpg")
        article_node = node(seo, "Article")
        assert article_node["@id"] == f"{url}#article"
        assert article_node["author"] == {"@id": person["@id"]}
        assert article_node["mainEntityOfPage"] == {"@id": f"{url}#webpage"}
        assert article_node["datePublished"] == "2026-11-30"
        assert article_node["image"]["url"].endswith("/media/original_images/cover.jpg")

    def test_article_without_author_has_no_person_node(self, home):
        _index, article = article_setup(home)
        types = [item["@type"] for item in serialize_entry(article.specific)["seo"]["jsonld"]]
        assert types == ["WebPage", "BreadcrumbList", "Article"]

    def test_descriptions_fall_back_to_the_intro_then_the_site_default(self, home):
        page = standard_page(home, "About", intro="Who we are.")
        bare = standard_page(home, "Bare")
        assert serialize_entry(page.specific)["seo"]["description"] == "Who we are."
        assert serialize_entry(bare.specific)["seo"]["description"] == ""

        seo_settings = SeoSettings.for_site(home.get_site())
        seo_settings.default_description = "A design studio."
        seo_settings.save()
        assert serialize_entry(bare.specific)["seo"]["description"] == "A design studio."

    def test_social_image_wins_then_the_site_default_share_image(self, home):
        default = make_image("Default share", description="Studio")
        seo_settings = SeoSettings.for_site(home.get_site())
        seo_settings.default_share_image = default
        seo_settings.save()
        page = standard_page(home, "About")
        assert serialize_entry(page.specific)["seo"]["og"]["image"]["id"] == default.pk

        social = make_image("Social")
        page.social_image = social
        page.save_revision().publish()
        assert serialize_entry(page.specific)["seo"]["og"]["image"]["id"] == social.pk

    def test_sitemap_lists_the_images_the_page_shows(self, home):
        cover, first, second, inline, social = (
            make_image(title) for title in ("Cover", "First", "Second", "Inline", "Social")
        )
        _index, article = article_setup(home)
        article.image = cover
        article.social_image = social
        article.body = body_with_images(
            block_image=first, gallery_images=[second, cover], inline_image=inline
        )
        article.save_revision().publish()

        images = serialize_entry(ArticlePage.objects.get(pk=article.pk))["seo"]["sitemap"]["images"]

        assert images == [
            "/media/original_images/cover.jpg",
            "/media/original_images/inline.jpg",
            "/media/original_images/first.jpg",
            "/media/original_images/second.jpg",
        ]

    def test_noindex_pages_stay_out_of_the_sitemap_and_llms_txt(self, home):
        page = standard_page(home, "Thanks", robots_index=False)
        seo = serialize_entry(page.specific)["seo"]
        assert seo["robots"] == {"index": False, "follow": True}
        assert seo["sitemap"]["include"] is False
        assert seo["llms"]["include"] is False


class TestGlobalsSeo:
    def test_production_url_falls_back_to_the_wagtail_site_while_unset(self, home):
        SiteStatusSettings.objects.all().delete()
        site = serialize_globals()["site"]
        assert site == {
            "name": "My website",
            "status": "staging",
            "production_url": "http://localhost",
            "language": "en",
        }

    def test_organization_node(self, home):
        organization = OrganizationSettings.for_site(home.get_site())
        organization.name = "Example Co"
        organization.telephone = "+12025550123"
        organization.street_address = "1 Example Plaza NW"
        organization.address_country = "US"
        organization.save()

        seo = serialize_globals()["seo"]

        assert seo["jsonld"][0] == {
            "@type": "Organization",
            "@id": "https://www.example.com/#organization",
            "name": "Example Co",
            "url": "https://www.example.com/",
            "telephone": "+12025550123",
            "address": {
                "@type": "PostalAddress",
                "streetAddress": "1 Example Plaza NW",
                "addressCountry": "US",
            },
        }
        assert seo["jsonld"][1]["@type"] == "WebSite"
        assert seo["robots_txt"] == "User-agent: *\nAllow: /\n"
        assert seo["indexnow_key"] is None


class TestGoLiveChecks:
    URL = "/admin/headless-seo/go-live/"

    def starter_checks(self, admin_client):
        checks = admin_client.get(self.URL).context["checks"]
        return {str(check.label): check for check in checks[4:]}  # after the package's own

    def test_a_missing_deploy_hook_blocks_going_live(self, home, admin_client, settings):
        settings.CLOUDFLARE_DEPLOY_HOOK_URL = ""
        checks = self.starter_checks(admin_client)
        assert checks["The website is rebuilt after changes"].required is True
        assert checks["The website is rebuilt after changes"].passed is False

        admin_client.post(self.URL, {"action": "go_live"})

        assert SiteStatusSettings.objects.get().status == SiteStatus.STAGING

    def test_untracked_builds_block_going_live(self, home, admin_client, settings):
        # Without build tracking nobody would notice the live site's builds failing.
        settings.CLOUDFLARE_DEPLOY_HOOK_URL = "https://hooks.example.com/deploy"
        settings.CLOUDFLARE_API_TOKEN = ""
        check = self.starter_checks(admin_client)["Build results are tracked"]
        assert (check.required, check.passed) == (True, False)

        admin_client.post(self.URL, {"action": "go_live"})

        assert SiteStatusSettings.objects.get().status == SiteStatus.STAGING

    def test_recommendations(self, home, admin_client, settings):
        settings.CLOUDFLARE_DEPLOY_HOOK_URL = "https://hooks.example.com/deploy"
        checks = self.starter_checks(admin_client)
        assert [check.required for check in checks.values()] == [True, True, False, False]
        assert not any(check.passed for check in list(checks.values())[1:])
        assert "FRONTEND_URL is https://staging.example.com" in (
            checks["Previews open on the production domain"].help_text
        )

        settings.CLOUDFLARE_ACCOUNT_ID = "account-id"
        settings.CLOUDFLARE_API_TOKEN = "api-token"
        settings.FRONTEND_URL = "https://www.example.com"
        tracking = TrackingSettings.load()
        tracking.ga4_measurement_id = "G-ABC123"
        tracking.save()

        assert all(check.passed for check in self.starter_checks(admin_client).values())
