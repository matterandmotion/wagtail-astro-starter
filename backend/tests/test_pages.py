import pytest
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from wagtail.images import get_image_model
from wagtail.models import Page, ReferenceIndex
from wagtail.test.utils.form_data import nested_form_data, streamfield

from core.validators import is_reserved_top_level_slug, validate_link_url
from headless.models import DirtyKey, Snapshot
from headless.snapshots import mark_all_dirty
from pages.blocks import LinkBlock, RequiredLinkBlock
from pages.models import Person, StandardPage

from .conftest import settle, standard_page

pytestmark = pytest.mark.django_db


def page_form(title, slug):
    return nested_form_data(
        {"title": title, "slug": slug, "intro": "", "body": streamfield([]), "action-publish": "1"}
    )


class TestSearchDescriptionLimit:
    def edit(self, admin_client, page, description):
        data = page_form("About", "about")
        data["search_description"] = description
        return admin_client.post(f"/admin/pages/{page.pk}/edit/", data)

    def test_the_editor_stops_typing_at_the_limit(self, home, admin_client, settings):
        page = standard_page(home, "About")
        response = admin_client.get(f"/admin/pages/{page.pk}/edit/")
        assert f'maxlength="{settings.SEARCH_DESCRIPTION_MAX_LENGTH}"' in response.content.decode()

    def test_a_description_at_the_limit_is_published(self, home, admin_client, settings):
        page = standard_page(home, "About")
        description = "x" * settings.SEARCH_DESCRIPTION_MAX_LENGTH
        assert self.edit(admin_client, page, description).status_code == 302
        page.refresh_from_db()
        assert page.search_description == description

    def test_a_longer_description_is_refused(self, home, admin_client, settings):
        page = standard_page(home, "About", search_description="Short.")
        response = self.edit(admin_client, page, "x" * (settings.SEARCH_DESCRIPTION_MAX_LENGTH + 1))
        assert response.status_code == 200
        assert "at most 160 characters" in response.content.decode()
        page.refresh_from_db()
        assert page.search_description == "Short."

    def test_a_site_can_change_the_limit(self, home, admin_client, settings):
        settings.SEARCH_DESCRIPTION_MAX_LENGTH = 200
        page = standard_page(home, "About")
        assert self.edit(admin_client, page, "x" * 200).status_code == 302


class TestReservedSlugs:
    @pytest.mark.parametrize(
        ("slug", "reserved"),
        [
            ("api", True),
            ("media", True),
            ("cdn-cgi", True),
            ("404", True),
            ("500", True),
            ("_astro", True),
            ("_headers", True),
            ("_redirects", True),
            ("_anything", True),
            ("apis", False),
            ("my_page", False),
            ("about", False),
        ],
    )
    def test_reserved_slugs(self, slug, reserved):
        assert is_reserved_top_level_slug(slug) is reserved

    @pytest.mark.parametrize("slug", ["api", "_headers", "_redirects"])
    def test_admin_refuses_a_reserved_slug_under_the_home_page(self, home, admin_client, slug):
        response = admin_client.post(
            f"/admin/pages/add/pages/standardpage/{home.pk}/", page_form("Reserved", slug)
        )
        assert response.status_code == 200
        assert "reserved for the website itself" in response.content.decode()
        assert not StandardPage.objects.filter(slug=slug).exists()

    def test_admin_allows_the_same_slug_deeper_in_the_tree(self, home, admin_client):
        parent = standard_page(home, "Docs")
        response = admin_client.post(
            f"/admin/pages/add/pages/standardpage/{parent.pk}/", page_form("API", "api")
        )
        assert response.status_code == 302
        assert StandardPage.objects.get(slug="api").url_path == "/home/docs/api/"

    @pytest.mark.parametrize("slug", ["media", "_redirects"])
    def test_admin_refuses_renaming_to_a_reserved_slug(self, home, admin_client, slug):
        page = standard_page(home, "About")
        response = admin_client.post(f"/admin/pages/{page.pk}/edit/", page_form("About", slug))
        assert response.status_code == 200
        assert "reserved for the website itself" in response.content.decode()
        page.refresh_from_db()
        assert page.slug == "about"

    @pytest.mark.parametrize("slug", ["_astro", "_headers", "cdn-cgi"])
    def test_creating_in_code_is_refused_too(self, home, slug):
        with pytest.raises(ValidationError) as error:
            standard_page(home, "Reserved", slug=slug)
        assert "slug" in error.value.message_dict

    @pytest.mark.parametrize("slug", ["api", "_headers"])
    def test_moving_a_page_to_the_top_level_is_refused(self, home, admin_client, slug):
        parent = standard_page(home, "Docs")
        page = standard_page(parent, "Reserved", slug=slug)
        response = admin_client.post(f"/admin/pages/{page.pk}/move/{home.pk}/confirm/")
        assert response.status_code == 302
        assert response["Location"] == f"/admin/pages/{page.pk}/move/"
        page.refresh_from_db()
        assert page.get_parent().pk == parent.pk

    def test_moving_elsewhere_still_works(self, home, admin_client):
        docs = standard_page(home, "Docs")
        page = standard_page(home, "Guide")
        admin_client.post(f"/admin/pages/{page.pk}/move/{docs.pk}/confirm/")
        page.refresh_from_db()
        assert page.get_parent().pk == docs.pk

    @pytest.mark.parametrize("slug", ["api", "_redirects"])
    def test_copying_a_page_to_the_top_level_is_refused(self, home, admin_client, slug):
        parent = standard_page(home, "Docs")
        page = standard_page(parent, "Reserved", slug=slug)
        response = admin_client.post(
            f"/admin/pages/{page.pk}/copy/",
            {"new_title": "Reserved", "new_slug": slug, "new_parent_page": home.pk},
        )
        assert response.status_code == 200
        assert "reserved for the website itself" in response.content.decode()
        assert StandardPage.objects.filter(slug=slug).count() == 1


class TestLinks:
    def test_external_links_need_a_label(self):
        with pytest.raises(ValidationError):
            LinkBlock().clean({"page": None, "document": None, "url": "https://example.org"})

    def test_only_one_target(self, home):
        with pytest.raises(ValidationError):
            LinkBlock().clean(
                {"page": home, "document": None, "url": "https://example.org", "label": "x"}
            )

    def test_optional_and_required_links(self):
        empty = {"page": None, "document": None, "url": "", "label": ""}
        LinkBlock().clean(empty)
        with pytest.raises(ValidationError):
            RequiredLinkBlock().clean(empty)

    @pytest.mark.parametrize(
        ("value", "valid"),
        [
            ("https://example.org", True),
            ("mailto:hello@example.com", True),
            ("tel:+4412345", True),
            # Some partner sites still have no https; the frontend links to them too.
            ("http://example.org", True),
            ("javascript:alert(1)", False),
            ("ftp://example.org", False),
            ("https://", False),
        ],
    )
    def test_link_block_url_schemes(self, value, valid):
        if valid:
            validate_link_url(value)
        else:
            with pytest.raises(ValidationError):
                validate_link_url(value)

    @pytest.mark.parametrize(
        ("url", "valid"),
        [
            ("https://example.org/ada/", True),
            ("http://example.org/ada/", False),
            ("mailto:ada@example.org", False),
            ("ftp://example.org", False),
        ],
    )
    def test_person_links_are_web_pages(self, url, valid):
        # The contract's Person.url is an https URL (it is also JSON-LD Person.url).
        person = Person(name="Ada", url=url)
        if valid:
            person.full_clean()
        else:
            with pytest.raises(ValidationError):
                person.full_clean()


class TestSystemChecks:
    def test_page_models_need_serializers(self, monkeypatch):
        from headless import checks
        from headless.serializers import pages

        monkeypatch.delitem(pages.PAGE_SERIALIZERS, StandardPage)
        errors = checks.check_serializers_cover_content(app_configs=None)
        assert [error.id for error in errors] == ["headless.E001"]

    def test_body_blocks_need_serializers(self, monkeypatch):
        from headless import checks
        from headless.serializers import blocks

        monkeypatch.delitem(blocks.BLOCK_SERIALIZERS, "quote")
        errors = checks.check_serializers_cover_content(app_configs=None)
        assert [error.id for error in errors] == ["headless.E003"]
        # Not the whole list of fields: a site's own page types with a body add
        # theirs to it, and this test should not need editing for each one.
        message = errors[0].msg
        assert message.startswith("Block 'quote' (in ")
        assert message.endswith(") has no headless serializer.")
        assert "pages.StandardPage.body" in message

    def test_blocks_of_every_page_stream_field_need_serializers(self, monkeypatch):
        from wagtail.blocks import StreamBlock

        from headless import checks
        from pages.blocks import QuoteBlock

        field = StandardPage._meta.get_field("body")
        monkeypatch.setattr(field, "stream_block", StreamBlock([("pull_quote", QuoteBlock())]))
        errors = checks.check_serializers_cover_content(app_configs=None)
        assert [error.msg for error in errors] == [
            "Block 'pull_quote' (in pages.StandardPage.body) has no headless serializer."
        ]


class TestDemoContent:
    def test_seed_demo_is_idempotent(self, home):
        call_command("seed_demo", stdout=None)
        first = dict(Snapshot.objects.values_list("key", "hash"))
        pages = Page.objects.count()

        call_command("seed_demo", stdout=None)

        assert Page.objects.count() == pages
        assert dict(Snapshot.objects.values_list("key", "hash")) == first
        assert not DirtyKey.objects.exists()

    def test_rebuild_and_verify_snapshots(self, home, caplog):
        call_command("seed_demo")
        call_command("rebuild_snapshots", "--no-build")
        assert not DirtyKey.objects.exists()

        # Simulate drift: a snapshot changed behind the backend's back.
        Snapshot.objects.filter(key=f"page:{home.pk}").update(payload={}, hash="stale")
        call_command("verify_snapshots")

        assert Snapshot.objects.get(key=f"page:{home.pk}").hash != "stale"
        assert "Snapshot drift repaired" in caplog.text


class TestBenchmarkContent:
    def test_seed_benchmark_leaves_a_consistent_site(self, home):
        call_command("seed_benchmark", "--pages", "60", stdout=None)

        # 60 leaves (36 standard pages, 24 articles) in one section and one journal.
        section = Page.objects.get(slug="bench-section-1")
        journal = Page.objects.get(slug="bench-journal-1")
        assert section.get_children().live().count() == 36
        assert journal.get_children().live().count() == 24
        # The bulk load skips the per-save work, so it must leave the snapshots
        # exactly as a full re-serialization would, with nothing pending...
        assert not DirtyKey.objects.exists()
        mark_all_dirty()
        assert settle() == set()
        # ...and the reference index filled in, which cross-object invalidation needs.
        image = get_image_model().objects.get(title="Benchmark image 01")
        assert ReferenceIndex.get_references_to(image).exists()

    def test_seed_benchmark_restores_the_save_signal(self, home):
        call_command("seed_benchmark", "--pages", "1", stdout=None)

        standard_page(home, "After the load", "after-the-load")

        assert DirtyKey.objects.exists()

    def test_seed_benchmark_needs_a_fresh_database(self, home):
        call_command("seed_benchmark", "--pages", "1", stdout=None)

        with pytest.raises(CommandError, match="fresh database"):
            call_command("seed_benchmark", "--pages", "1", stdout=None)
