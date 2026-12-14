"""IndexNow: a live site announces the pages a deployment changed once its build succeeded."""

import datetime
import json
import urllib.error
from unittest import mock

import pytest
from django.utils import timezone
from wagtail.models import Page
from wagtail_headless_seo.models import SiteStatus, SiteStatusSettings

from headless import builds
from headless.models import ChangedPath, Deployment
from headless.snapshots import full_rebuild_token, mark_all_dirty, take_changed_paths
from site_settings.models import FooterSettings

from .conftest import BUILD_UUID, FakeResponse, settle, standard_page

pytestmark = pytest.mark.django_db

Status = Deployment.Status
INDEXNOW_KEY = "0123456789abcdef0123456789abcdef"
GO_LIVE_URL = "/admin/headless-seo/go-live/"


class IndexNowResponse:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


@pytest.fixture
def urlopen():
    """The IndexNow API, answering 200 OK."""
    with mock.patch("urllib.request.urlopen", return_value=IndexNowResponse()) as patched:
        yield patched


def submitted_urls(urlopen):
    return [json.loads(call.args[0].data)["urlList"] for call in urlopen.call_args_list]


@pytest.fixture
def built(home):
    mark_all_dirty()
    settle()
    take_changed_paths()


@pytest.fixture
def live(home):
    SiteStatusSettings.objects.update(status=SiteStatus.LIVE, indexnow_key=INDEXNOW_KEY)


def deployment(changed_paths, *, minutes_ago=0, status=Status.BUILDING):
    return Deployment.objects.create(
        reason="Content changed",
        status=status,
        triggered_at=timezone.now() - datetime.timedelta(minutes=minutes_ago),
        changed_paths=changed_paths,
    )


def succeed(deployment):
    builds.apply_build_result(deployment, {"status": "stopped", "build_outcome": "success"})


class TestRecordingChanges:
    def test_added_changed_moved_and_removed_entries_are_recorded(self, home, built):
        page = standard_page(home, "About")
        settle()
        assert take_changed_paths() == ["/about/"]

        page.intro = "New intro"
        page.save_revision().publish()
        settle()
        assert take_changed_paths() == ["/about/"]

        new_parent = standard_page(home, "New")
        settle()
        take_changed_paths()
        Page.objects.get(pk=page.pk).move(new_parent, pos="last-child")
        settle()
        assert take_changed_paths() == ["/about/", "/new/about/"]

        page.refresh_from_db()
        page.unpublish()
        settle()
        assert take_changed_paths() == ["/new/about/"]

    def test_drafts_and_site_wide_changes_are_not_recorded(self, home, built):
        home.save_revision()
        footer = FooterSettings.load()
        footer.text = "<p>New footer</p>"
        footer.save()
        settle()
        assert take_changed_paths() == []

    def test_a_deployment_takes_what_was_recorded_before_it_builds(self, home, built, hook):
        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        standard_page(home, "About")
        deployment = builds.schedule_build(reason="Content changed")

        builds.run_deployment(deployment.pk)

        deployment.refresh_from_db()
        assert deployment.changed_paths == ["/about/"]
        assert not ChangedPath.objects.exists()


class TestAnnouncing:
    def test_a_successful_build_announces_its_changes_and_earlier_unannounced_ones(
        self, home, live, urlopen
    ):
        failed = deployment(["/old/"], minutes_ago=30, status=Status.FAILED)
        announced = deployment(["/older/"], minutes_ago=40, status=Status.SUCCEEDED)
        announced.changes_announced = True
        announced.save()
        current = deployment(["/about/", "/old/"], minutes_ago=10)
        later = deployment(["/later/"], minutes_ago=1, status=Status.QUEUED)

        succeed(current)

        assert submitted_urls(urlopen) == [
            ["https://www.example.com/about/", "https://www.example.com/old/"]
        ]
        failed.refresh_from_db()
        later.refresh_from_db()
        assert failed.changes_announced is True
        assert later.changes_announced is False

        succeed(later)
        assert submitted_urls(urlopen)[-1] == ["https://www.example.com/later/"]

    def test_each_change_is_announced_once(self, home, live, urlopen):
        current = deployment(["/about/"])
        succeed(current)
        succeed(current)  # the sync sees the same success again
        builds.after_successful_deploy(current)
        assert len(urlopen.call_args_list) == 1

    def test_staging_sites_announce_nothing(self, home, urlopen):
        current = deployment(["/about/"])
        succeed(current)
        urlopen.assert_not_called()
        current.refresh_from_db()
        # Changes made in staging are never announced later; going live announces everything.
        assert current.changes_announced is True

    def test_indexnow_errors_are_logged_and_never_raised(self, home, live, caplog):
        current = deployment(["/about/"])
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            succeed(current)
        current.refresh_from_db()
        assert current.status == Status.SUCCEEDED
        assert "IndexNow" in caplog.text

    def test_unexpected_failures_never_stop_the_deployment_sync(
        self, home, live, cloudflare_api, monkeypatch, caplog
    ):
        responses, _ = cloudflare_api
        other_uuid = "11111111-2222-4333-8444-555555555555"
        for build_uuid in (BUILD_UUID, other_uuid):
            responses[build_uuid] = FakeResponse(
                body={"result": {"status": "stopped", "build_outcome": "success"}}
            )
            Deployment.objects.create(
                reason="Content changed",
                status=Status.BUILDING,
                build_uuid=build_uuid,
                changed_paths=["/about/"],
            )

        def broken(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr("wagtail_headless_seo.indexnow.submit", broken)

        assert builds.sync_deployments() == 2
        assert set(Deployment.objects.values_list("status", flat=True)) == {Status.SUCCEEDED}
        assert "IndexNow announcement failed" in caplog.text


class TestGoingLive:
    def test_going_live_rebuilds_everything_and_announces_every_page(
        self,
        home,
        built,
        hook,
        cloudflare_api,
        admin_client,
        urlopen,
        django_capture_on_commit_callbacks,
    ):
        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        standard_page(home, "About")
        settle()
        take_changed_paths()
        token = full_rebuild_token()

        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.post(GO_LIVE_URL, {"action": "go_live"})

        assert response.status_code == 302
        assert SiteStatusSettings.objects.get().status == SiteStatus.LIVE
        assert full_rebuild_token() != token
        [deployment] = Deployment.objects.all()
        assert deployment.full_rebuild is True
        assert deployment.status == Status.QUEUED
        assert deployment.changed_paths == ["/", "/about/"]

        succeed(deployment)

        assert submitted_urls(urlopen) == [
            ["https://www.example.com/", "https://www.example.com/about/"]
        ]

    def test_returning_to_staging_rebuilds_everything_and_announces_nothing(
        self, home, built, live, admin_client, django_capture_on_commit_callbacks
    ):
        token = full_rebuild_token()
        with django_capture_on_commit_callbacks(execute=True):
            admin_client.post(GO_LIVE_URL, {"action": "return_to_staging"})

        assert full_rebuild_token() != token
        deployment = Deployment.objects.get()
        assert deployment.reason == "Site status changed from live to staging"
        assert deployment.changed_paths == []
