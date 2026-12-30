"""Every dependency rule: what a change marks dirty and what really gets regenerated."""

import pytest
from wagtail.contrib.redirects.models import Redirect
from wagtail.models import Page, PageViewRestriction, Site
from wagtail_headless_seo.models import (
    CrawlerSettings,
    OrganizationSettings,
    SeoSettings,
    SiteStatus,
    SiteStatusSettings,
)

from headless.dependencies import GLOBALS_KEY, REDIRECTS_KEY
from headless.models import DirtyKey, Snapshot
from headless.snapshots import SnapshotError, mark_all_dirty
from pages.models import ArticleIndexPage, Person, StandardPage
from site_settings.models import FooterSettings, NavigationSettings

from .conftest import add_page, article_setup, make_image, settle, standard_page

pytestmark = pytest.mark.django_db


def key(page):
    return f"page:{page.pk}"


def payload(page):
    return Snapshot.objects.get(key=key(page)).payload


def dirty_keys():
    return set(DirtyKey.objects.values_list("key", flat=True))


def rich_link(page):
    return f'<p><a linktype="page" id="{page.pk}">link</a></p>'


@pytest.fixture
def built(home):
    """A built site: helper to rebuild all snapshots, then start each test from a clean slate."""

    def build():
        mark_all_dirty()
        settle()
        assert not dirty_keys()

    build()
    return build


def body_with_link(target):
    return [{"type": "paragraph", "value": {"content": rich_link(target)}}]


class TestPages:
    def test_publishing_a_new_page_creates_its_entry(self, home, built):
        page = standard_page(home, "About")
        assert key(page) in dirty_keys()
        assert key(page) in settle()
        assert payload(page)["path"] == "/about/"

    def test_saving_a_draft_does_not_change_the_snapshot(self, home, built):
        page = standard_page(home, "About")
        settle()
        page.title = "About (draft)"
        page.save_revision()
        assert key(page) in dirty_keys()
        assert settle() == set()
        assert payload(page)["title"] == "About"

    def test_unpublishing_removes_the_entry_and_updates_referencing_pages(self, home, built):
        target = standard_page(home, "Target")
        source = standard_page(home, "Source", body=body_with_link(target))
        settle()
        assert 'href="/target/"' in str(payload(source)["data"]["body"])

        target.unpublish()
        changed = settle()

        assert {key(target), key(source)} <= changed
        assert not Snapshot.objects.filter(key=key(target)).exists()
        assert "href" not in payload(source)["data"]["body"][0]["value"]["content"][0]["html"]

    def test_deleting_a_page_removes_it_and_updates_referencing_pages(self, home, built):
        target = standard_page(home, "Target")
        source = standard_page(home, "Source", body=body_with_link(target))
        settle()

        Page.objects.get(pk=target.pk).delete()
        changed = settle()

        assert {key(target), key(source)} <= changed
        assert not Snapshot.objects.filter(key=key(target)).exists()

    def test_deleting_a_subtree_removes_every_descendant(self, home, built):
        parent = standard_page(home, "Parent")
        child = standard_page(parent, "Child")
        settle()

        Page.objects.get(pk=parent.pk).delete()
        settle()

        assert not Snapshot.objects.filter(key__in=[key(parent), key(child)]).exists()

    def test_moving_a_page_updates_descendants_references_parents_and_redirects(self, home, built):
        old_parent = standard_page(home, "Old")
        new_parent = standard_page(home, "New")
        moved = standard_page(old_parent, "Moved")
        child = standard_page(moved, "Child")
        source = standard_page(home, "Source", body=body_with_link(child))
        settle()

        Page.objects.get(pk=moved.pk).move(new_parent, pos="last-child")
        changed = settle()

        assert {key(moved), key(child), key(source), REDIRECTS_KEY} <= changed
        assert payload(child)["path"] == "/new/moved/child/"
        assert payload(child)["breadcrumbs"][1] == {"title": "New", "path": "/new/"}
        assert 'href="/new/moved/child/"' in str(payload(source)["data"]["body"])
        # Wagtail auto-creates redirects from the old paths.
        redirects = Snapshot.objects.get(key=REDIRECTS_KEY).payload["items"]
        assert {"from": "/old/moved/child/", "to": "/new/moved/child/", "status": 301} in redirects

    def test_changing_a_slug_updates_descendants_and_references(self, home, built):
        parent = standard_page(home, "Parent")
        child = standard_page(parent, "Child")
        source = standard_page(home, "Source", body=body_with_link(child))
        settle()

        parent.slug = "renamed"
        parent.save_revision().publish()
        changed = settle()

        assert {key(parent), key(child), key(source)} <= changed
        assert payload(child)["path"] == "/renamed/child/"
        assert 'href="/renamed/child/"' in str(payload(source)["data"]["body"])

    def test_renaming_a_page_updates_descendant_breadcrumbs(self, home, built):
        parent = standard_page(home, "Parent")
        child = standard_page(parent, "Child")
        settle()

        parent.title = "Renamed parent"
        parent.save_revision().publish()
        changed = settle()

        assert key(child) in changed
        assert payload(child)["breadcrumbs"][1]["title"] == "Renamed parent"

    def test_other_page_changes_leave_descendants_alone(self, home, built):
        parent = standard_page(home, "Parent")
        child = standard_page(parent, "Child")
        settle()

        parent.intro = "New intro"
        parent.save_revision().publish()

        assert settle() == {key(parent)}
        assert key(child) not in dirty_keys()

    def test_article_changes_update_the_parent_index(self, home, built):
        index, article = article_setup(home)
        settle()

        article.excerpt = "Updated excerpt"
        article.save_revision().publish()

        assert settle() == {key(article), key(index)}
        assert payload(index)["data"]["articles"][0]["excerpt"] == "Updated excerpt"

    def test_unpublishing_an_article_removes_it_from_the_index(self, home, built):
        index, article = article_setup(home)
        settle()

        article.unpublish()
        settle()

        assert payload(index)["data"]["articles"] == []

    def test_moving_an_article_updates_the_old_and_new_index(self, home, built):
        old_index, article = article_setup(home)
        new_index = add_page(home, ArticleIndexPage(title="News", slug="news"))
        settle()

        Page.objects.get(pk=article.pk).move(new_index, pos="last-child")
        changed = settle()

        assert {key(article), key(old_index), key(new_index)} <= changed
        assert payload(old_index)["data"]["articles"] == []
        assert payload(new_index)["data"]["articles"][0]["path"] == "/news/first-post/"

    def test_menu_reference_updates_globals(self, home, built):
        page = standard_page(home, "About")
        navigation = NavigationSettings.load()
        navigation.primary = [
            {"type": "item", "value": {"page": page.pk, "label": "", "children": []}}
        ]
        navigation.save()
        settle()
        assert (
            Snapshot.objects.get(key=GLOBALS_KEY).payload["navigation"]["primary"][0]["label"]
            == "About"
        )

        page.title = "About us"
        page.save_revision().publish()
        changed = settle()

        assert GLOBALS_KEY in changed
        globals_payload = Snapshot.objects.get(key=GLOBALS_KEY).payload
        assert globals_payload["navigation"]["primary"][0]["label"] == "About us"

    def test_view_restriction_hides_the_page_and_its_descendants(self, home, built):
        parent = standard_page(home, "Members")
        child = standard_page(parent, "Child")
        settle()

        restriction = PageViewRestriction.objects.create(
            page=parent, restriction_type=PageViewRestriction.PASSWORD, password="secret"
        )
        settle()
        assert not Snapshot.objects.filter(key__in=[key(parent), key(child)]).exists()

        restriction.delete()
        settle()
        assert Snapshot.objects.filter(key__in=[key(parent), key(child)]).count() == 2


class TestReferencedContent:
    def test_image_change_updates_pages_using_it(self, home, built):
        image = make_image("Hero")
        page = standard_page(
            home,
            "Gallery",
            body=[{"type": "image", "value": {"image": image.pk, "alt": "", "caption": ""}}],
        )
        other = standard_page(home, "Other")
        settle()

        image.description = "A new description"
        image.save()

        assert key(page) in dirty_keys()
        assert key(other) not in dirty_keys()
        settle()
        assert payload(page)["data"]["body"][0]["value"]["image"]["alt"] == "A new description"

    def test_image_deletion_updates_pages_using_it(self, home, built):
        image = make_image("Hero")
        page = standard_page(
            home,
            "Gallery",
            body=[{"type": "image", "value": {"image": image.pk, "alt": "", "caption": ""}}],
        )
        settle()

        image.delete()
        settle()

        assert payload(page)["data"]["body"] == []

    def test_image_in_rich_text_is_tracked(self, home, built):
        image = make_image("Inline")
        html = f'<embed embedtype="image" id="{image.pk}" format="left" alt="x"/>'
        page = standard_page(home, "Rich", body=[{"type": "paragraph", "value": {"content": html}}])
        settle()

        image.focal_point_x, image.focal_point_y = 600, 400
        image.focal_point_width, image.focal_point_height = 100, 100
        image.save()
        settle()

        segment = payload(page)["data"]["body"][0]["value"]["content"][0]
        assert segment["image"]["focal_point"] == {"x": 0.5, "y": 0.5}

    def test_snippet_change_updates_articles_and_their_index(self, home, built):
        person = Person.objects.create(name="Ada")
        index, article = article_setup(home)
        article.author = person
        article.save_revision().publish()
        settle()

        person.role = "Director"
        person.save()

        assert settle() == {key(article), key(index)}
        assert payload(index)["data"]["articles"][0]["author"]["role"] == "Director"

    def test_image_used_by_a_snippet_reaches_pages_through_the_snippet(self, home, built):
        portrait = make_image("Portrait")
        person = Person.objects.create(name="Ada", image=portrait)
        index, article = article_setup(home)
        article.author = person
        article.save_revision().publish()
        settle()

        portrait.description = "Ada smiling"
        portrait.save()

        assert {key(article), key(index)} <= settle()
        assert payload(article)["data"]["author"]["image"]["alt"] == "Ada smiling"

    def test_default_share_image_change_updates_every_entry(self, home, built):
        image = make_image("Share")
        seo_settings = SeoSettings.for_site(home.get_site())
        seo_settings.default_share_image = image
        seo_settings.save()
        page = standard_page(home, "About")
        mark_all_dirty()
        settle()

        image.description = "Our studio"
        image.save()

        assert {key(home), key(page), GLOBALS_KEY} <= dirty_keys()
        settle()
        assert payload(page)["seo"]["og"]["image"]["alt"] == "Our studio"

    def test_document_change_updates_rich_text_links(self, home, built):
        from django.core.files.base import ContentFile
        from wagtail.documents import get_document_model

        document = get_document_model().objects.create(
            title="Brochure", file=ContentFile(b"pdf", name="brochure.pdf")
        )
        html = f'<p><a linktype="document" id="{document.pk}">brochure</a></p>'
        page = standard_page(home, "Docs", body=[{"type": "paragraph", "value": {"content": html}}])
        settle()

        document.file = ContentFile(b"pdf2", name="brochure-2026.pdf")
        document.save()
        settle()

        assert 'href="/media/documents/brochure-2026.pdf"' in str(payload(page)["data"]["body"])


class TestSiteWide:
    def test_settings_change_updates_globals_only(self, home, built):
        page = standard_page(home, "About")
        settle()

        footer = FooterSettings.load()
        footer.text = "<p>New footer</p>"
        footer.save()

        assert dirty_keys() == {GLOBALS_KEY}
        assert settle() == {GLOBALS_KEY}
        assert key(page) not in dirty_keys()

    def test_settings_reference_to_an_image_updates_globals(self, home, built):
        image = make_image("Logo")
        footer = FooterSettings.load()
        footer.text = f'<embed embedtype="image" id="{image.pk}" format="left" alt=""/>'
        footer.save()
        settle()

        image.description = "Our logo"
        image.save()

        assert GLOBALS_KEY in dirty_keys()

    def test_redirect_changes_update_redirects(self, home, built):
        target = standard_page(home, "About")
        settle()

        redirect = Redirect.objects.create(old_path="/old", redirect_page=target)
        assert REDIRECTS_KEY in settle()
        redirect.delete()
        assert REDIRECTS_KEY in settle()
        assert Snapshot.objects.get(key=REDIRECTS_KEY).payload["items"] == []

    def test_site_change_marks_everything(self, home, built):
        page = standard_page(home, "About")
        settle()

        site = Site.objects.get(is_default_site=True)
        site.site_name = "Renamed Co"
        site.save()

        assert {key(home), key(page), GLOBALS_KEY, REDIRECTS_KEY} <= dirty_keys()
        changed = settle()
        assert {key(page), GLOBALS_KEY} <= changed
        assert payload(page)["seo"]["title"] == "About | Renamed Co"


class TestSeoSettings:
    """The package's settings announce real changes after commit (seo_settings_changed)."""

    @pytest.fixture(autouse=True)
    def queued_tasks(self, settings):
        # Commit callbacks run in these tests; keep the drain they queue from
        # running too, so each test sees what was marked.
        settings.TASKS = {"default": {"BACKEND": "django_tasks.backends.dummy.DummyBackend"}}

    @pytest.fixture
    def site(self, home):
        return home.get_site()

    def test_search_settings_change_updates_every_entry_and_globals(
        self, home, built, site, django_capture_on_commit_callbacks
    ):
        page = standard_page(home, "About")
        settle()

        seo_settings = SeoSettings.for_site(site)
        with django_capture_on_commit_callbacks(execute=True):
            seo_settings.title_template = "{page_title} · {site_name}"
            seo_settings.home_title_template = "{site_name} · studio"
            seo_settings.save()

        assert {key(home), key(page), GLOBALS_KEY} <= dirty_keys()
        assert {key(home), key(page)} <= settle()
        assert payload(page)["seo"]["title"] == "About · My website"
        assert payload(home)["seo"]["title"] == "My website · studio"

    def test_production_url_change_updates_every_entry(
        self, home, built, site, django_capture_on_commit_callbacks
    ):
        page = standard_page(home, "About")
        settle()

        status = SiteStatusSettings.for_site(site)
        with django_capture_on_commit_callbacks(execute=True):
            status.production_url = "https://example.org"
            status.save()

        assert {key(page), GLOBALS_KEY} <= settle()
        assert payload(page)["seo"]["canonical"] == "https://example.org/about/"

    def test_going_live_updates_redirects(
        self, home, built, site, django_capture_on_commit_callbacks
    ):
        # The website serves its IndexNow key file once live; a redirect from it is left out.
        page = standard_page(home, "About")
        status = SiteStatusSettings.for_site(site)
        status.indexnow_key = "0123456789abcdef"
        status.save()
        Redirect.objects.create(old_path="/0123456789abcdef.txt", redirect_page=page)
        settle()
        assert Snapshot.objects.get(key=REDIRECTS_KEY).payload["items"] != []

        with django_capture_on_commit_callbacks(execute=True):
            status.status = SiteStatus.LIVE
            status.save()

        assert REDIRECTS_KEY in settle()
        assert Snapshot.objects.get(key=REDIRECTS_KEY).payload["items"] == []

    @pytest.mark.parametrize("model", [OrganizationSettings, CrawlerSettings])
    def test_site_wide_seo_changes_update_globals_only(
        self, home, built, site, model, django_capture_on_commit_callbacks
    ):
        standard_page(home, "About")
        settle()

        instance = model.for_site(site)
        with django_capture_on_commit_callbacks(execute=True):
            if model is OrganizationSettings:
                instance.name = "Example Co"
            else:
                instance.llms_summary = "A studio."
            instance.save()

        assert dirty_keys() == {GLOBALS_KEY}
        assert settle() == {GLOBALS_KEY}

    def test_saving_unchanged_settings_marks_nothing(
        self, home, built, site, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            # Creating the row with its defaults changes nothing either.
            seo_settings = SeoSettings.for_site(site)
            seo_settings.save()
        assert not dirty_keys()

    def test_settings_of_another_site_are_ignored(
        self, home, built, django_capture_on_commit_callbacks
    ):
        other = Site.objects.create(hostname="other.example.com", root_page=home)
        mark_all_dirty()
        settle()

        seo_settings = SeoSettings.for_site(other)
        with django_capture_on_commit_callbacks(execute=True):
            seo_settings.title_template = "{page_title}"
            seo_settings.save()
        assert not dirty_keys()


class TestDraining:
    def test_manifest_drains_dirty_keys_before_answering(self, home, built, api):
        page = standard_page(home, "About")
        assert key(page) in dirty_keys()

        response = api.get("/api/headless/v1/manifest")

        assert response.status_code == 200
        assert key(page) in [entry["id"] for entry in response.json()["entries"]]
        assert not dirty_keys()

    def test_a_key_marked_again_while_processing_is_processed_again(self, home, built, monkeypatch):
        page = standard_page(home, "About")
        from headless import snapshots

        original = snapshots.compute
        calls = []

        def compute_and_remark(snapshot_key):
            result = original(snapshot_key)
            if snapshot_key == key(page) and not calls:
                calls.append(snapshot_key)
                # Simulates an editor publishing again while the drain serializes.
                StandardPage.objects.filter(pk=page.pk).update(title="Edited meanwhile")
                snapshots.mark_dirty([snapshot_key])
            return result

        monkeypatch.setattr(snapshots, "compute", compute_and_remark)
        settle()

        assert payload(page)["title"] == "Edited meanwhile"
        assert not dirty_keys()

    def test_snapshots_are_built_on_first_use(self, home, api):
        assert not Snapshot.objects.exists()
        response = api.get("/api/headless/v1/manifest")
        assert response.status_code == 200
        assert response.json()["count"] == 1
        assert Snapshot.objects.filter(key__in=[GLOBALS_KEY, REDIRECTS_KEY]).count() == 2

    def test_a_failing_serializer_fails_the_drain_and_keeps_the_key(
        self, home, built, api, broken_pages
    ):
        page = standard_page(home, "About")
        broken_pages.add(page.pk)

        response = api.get("/api/headless/v1/manifest")

        assert response.status_code == 500
        assert key(page) in dirty_keys()
        with pytest.raises(
            SnapshotError, match=f"Could not serialize {key(page)}: ValueError: cannot serialize"
        ):
            settle()


class TestSerializationFailures:
    """A key that cannot be serialized blocks every drain; the admin is told which and why."""

    def test_the_failure_is_recorded_until_the_key_serializes(self, home, built, broken_pages):
        page = standard_page(home, "About")
        broken_pages.add(page.pk)
        with pytest.raises(SnapshotError):
            settle()
        failing = DirtyKey.objects.get(key=key(page))
        assert failing.error == "ValueError: cannot serialize About"
        assert failing.failing_since is not None

        # Publishing again marks it again: it keeps failing since the first time,
        # with the latest error.
        page.title = "About us"
        page.save_revision().publish()
        assert DirtyKey.objects.get(key=key(page)).error == "ValueError: cannot serialize About"
        with pytest.raises(SnapshotError):
            settle()
        again = DirtyKey.objects.get(key=key(page))
        assert again.failing_since == failing.failing_since
        assert again.error == "ValueError: cannot serialize About us"

        broken_pages.clear()
        assert key(page) in settle()
        assert not dirty_keys()
        assert payload(page)["title"] == "About us"

    def test_the_failure_clears_once_the_key_is_no_longer_needed(self, home, built, broken_pages):
        page = standard_page(home, "About")
        broken_pages.add(page.pk)
        with pytest.raises(SnapshotError):
            settle()

        page.unpublish()
        settle()

        assert not dirty_keys()
        assert not Snapshot.objects.filter(key=key(page)).exists()

    def test_a_key_marked_again_while_it_serializes_loses_its_failure(
        self, home, built, broken_pages, monkeypatch
    ):
        page = standard_page(home, "About")
        broken_pages.add(page.pk)
        with pytest.raises(SnapshotError):
            settle()
        broken_pages.clear()
        from headless import snapshots

        original = snapshots.compute

        def compute_and_remark(snapshot_key):
            snapshots.mark_dirty([snapshot_key])
            return original(snapshot_key)

        monkeypatch.setattr(snapshots, "compute", compute_and_remark)
        snapshots._process(key(page))

        remarked = DirtyKey.objects.get(key=key(page))
        assert (remarked.failing_since, remarked.error) == (None, "")

    def test_a_database_error_is_recorded_too(self, home, built, monkeypatch):
        """On PostgreSQL the failed query aborts the transaction; the record is written after it."""
        from django.db import connection

        from headless.serializers.pages import StandardPageSerializer

        page = standard_page(home, "About")

        def data(self, page):
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM no_such_table")

        monkeypatch.setattr(StandardPageSerializer, "data", data)
        with pytest.raises(SnapshotError, match="no_such_table"):
            settle()

        assert "no_such_table" in DirtyKey.objects.get(key=key(page)).error
