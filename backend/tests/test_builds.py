import datetime
import uuid

import pytest
import requests
from django.contrib.auth.models import Permission
from django.utils import timezone
from django_tasks import task_backends

from headless import builds
from headless.dependencies import GLOBALS_KEY
from headless.models import Deployment
from headless.serializers import SERIALIZER_VERSION
from headless.snapshots import SnapshotError, drain, full_rebuild_token, mark_all_dirty, mark_dirty

from .conftest import BUILD_UUID, HOOK_URL, FakeResponse, settle, standard_page

pytestmark = pytest.mark.django_db

Status = Deployment.Status


@pytest.fixture
def dummy_tasks(settings):
    settings.TASKS = {"default": {"BACKEND": "django_tasks.backends.dummy.DummyBackend"}}
    backend = task_backends["default"]
    return backend


def trigger_tasks(backend):
    return [r for r in backend.results if r.task.name == "trigger_build"]


def sync_tasks(backend):
    return [r for r in backend.results if r.task.name == "sync_deployment"]


class TestScheduling:
    def test_schedules_one_debounced_build(
        self, dummy_tasks, settings, django_capture_on_commit_callbacks
    ):
        settings.BUILD_DEBOUNCE_SECONDS = 60
        before = timezone.now()
        with django_capture_on_commit_callbacks(execute=True):
            deployment = builds.schedule_build(reason="Content changed")

        assert deployment.status == Status.SCHEDULED
        [result] = trigger_tasks(dummy_tasks)
        assert result.args == [deployment.pk, 0]
        delay = result.task.run_after - before
        assert datetime.timedelta(seconds=59) < delay < datetime.timedelta(seconds=62)

    def test_changes_while_scheduled_join_the_same_build(
        self, dummy_tasks, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            first = builds.schedule_build(reason="First change")
            second = builds.schedule_build(reason="Second change")

        assert first.pk == second.pk
        assert Deployment.objects.count() == 1
        assert len(trigger_tasks(dummy_tasks)) == 1

    def test_rebuild_now_skips_the_delay_and_joins_a_scheduled_build(
        self, dummy_tasks, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            scheduled = builds.schedule_build(reason="Content changed")
            manual = builds.schedule_build(reason="Rebuild requested", immediate=True)

        assert manual.pk == scheduled.pk
        delayed, immediate = trigger_tasks(dummy_tasks)
        assert delayed.task.run_after is not None
        assert immediate.task.run_after is None

    def test_a_failing_enqueue_after_commit_is_logged(
        self, monkeypatch, django_capture_on_commit_callbacks, caplog
    ):
        def broken(*args, **kwargs):
            raise RuntimeError("task queue unavailable")

        monkeypatch.setattr(builds, "_enqueue_trigger", broken)
        with django_capture_on_commit_callbacks(execute=True):
            deployment = builds.schedule_build(reason="Content changed")

        assert "task queue unavailable" in caplog.text
        assert Deployment.objects.get().pk == deployment.pk

    def test_a_new_build_is_scheduled_once_the_previous_one_fired(self, settings):
        first = builds.schedule_build(reason="One")
        builds.run_deployment(first.pk)
        second = builds.schedule_build(reason="Two")
        assert second.pk != first.pk

    def test_full_rebuild_changes_the_token_and_deploys(
        self, dummy_tasks, django_capture_on_commit_callbacks
    ):
        assert full_rebuild_token() == f"{SERIALIZER_VERSION}:0"
        with django_capture_on_commit_callbacks(execute=True):
            deployment = builds.request_full_rebuild()

        assert full_rebuild_token() == f"{SERIALIZER_VERSION}:1"
        assert deployment.full_rebuild is True
        [result] = trigger_tasks(dummy_tasks)
        assert result.task.run_after is None

    def test_snapshot_changes_schedule_a_build_and_unchanged_drains_do_not(self, home):
        mark_all_dirty()
        drain()
        assert Deployment.objects.filter(status=Status.SCHEDULED).count() == 1
        Deployment.objects.all().delete()

        home.save_revision()  # a draft: marked dirty, but its snapshot does not change
        drain()
        assert not Deployment.objects.exists()

        standard_page(home, "About")
        drain()
        assert Deployment.objects.get().reason.startswith("Content changed: page:")


class TestTriggering:
    def test_without_a_hook_the_deployment_is_skipped(self):
        deployment = builds.schedule_build(reason="Content changed")
        builds.run_deployment(deployment.pk)
        deployment.refresh_from_db()
        assert deployment.status == Status.SKIPPED
        assert deployment.finished_at is not None

    def test_calls_the_hook_and_records_the_build(self, hook):
        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        deployment = builds.schedule_build(reason="Content changed")

        builds.run_deployment(deployment.pk)

        deployment.refresh_from_db()
        assert hook.calls == [HOOK_URL]
        assert deployment.status == Status.QUEUED
        assert deployment.build_uuid == uuid.UUID(BUILD_UUID)
        assert deployment.triggered_at is not None

    def test_a_build_already_queued_at_cloudflare_is_recorded_as_merged(self, hook):
        hook(
            FakeResponse(
                body={
                    "success": True,
                    "result": {
                        "build_uuid": BUILD_UUID,
                        "status": "queued",
                        "already_exists": True,
                    },
                }
            )
        )
        deployment = builds.schedule_build(reason="Content changed")
        builds.run_deployment(deployment.pk)
        deployment.refresh_from_db()
        assert deployment.status == Status.DEDUPLICATED
        assert deployment.build_uuid == uuid.UUID(BUILD_UUID)

    @pytest.mark.parametrize(
        "response",
        [
            FakeResponse(status_code=500, body={"success": False}),
            FakeResponse(status_code=200, body=None),
            FakeResponse(status_code=200, body={"success": True, "result": {}}),
            requests.ConnectionError(f"cannot reach {HOOK_URL}"),
        ],
    )
    def test_hook_failures_are_recorded_without_leaking_the_hook_url(self, hook, response, caplog):
        hook(response)
        deployment = builds.schedule_build(reason="Content changed")

        # The immediate backend runs each retry at once instead of minutes later.
        builds.run_deployment(deployment.pk)

        deployment.refresh_from_db()
        assert deployment.status == Status.ERROR
        assert len(hook.calls) == deployment.trigger_attempts == 4
        assert deployment.message.startswith("The deploy hook call failed 4 times")
        assert "secret-hook-id" not in deployment.message
        assert "secret-hook-id" not in caplog.text

    def test_each_deployment_triggers_once(self, hook):
        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        deployment = builds.schedule_build(reason="Content changed")
        builds.run_deployment(deployment.pk)
        builds.run_deployment(deployment.pk)
        assert hook.calls == [HOOK_URL]

    def test_dirty_keys_are_drained_before_the_hook_fires(self, home, hook):
        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        mark_all_dirty()
        settle()
        page = standard_page(home, "About")
        deployment = builds.schedule_build(reason="Content changed")

        builds.run_deployment(deployment.pk)

        from headless.models import DirtyKey, Snapshot

        assert not DirtyKey.objects.exists()
        assert Snapshot.objects.filter(key=f"page:{page.pk}").exists()
        # The drained change is part of this build; no second build is scheduled.
        assert not Deployment.objects.filter(status=Status.SCHEDULED).exists()


class TestTriggerRetries:
    """A failed hook call (rate limit, network) is retried after 1, 5 and 15 minutes."""

    def test_a_failed_call_is_retried_later(self, hook, dummy_tasks):
        hook(FakeResponse(status_code=429, body={"success": False}))
        deployment = builds.schedule_build(reason="Content changed", immediate=True)
        before = timezone.now()

        builds.run_deployment(deployment.pk)

        deployment.refresh_from_db()
        assert deployment.status == Status.RETRYING
        assert not deployment.is_finished
        assert deployment.message == (
            "The deploy hook call failed (HTTP 429); trying again in 1 min."
        )
        retry = trigger_tasks(dummy_tasks)[-1]
        # The retry task is for the second call, after one failed attempt.
        assert retry.args == [deployment.pk, 1]
        delay = retry.task.run_after - before
        assert datetime.timedelta(seconds=59) < delay < datetime.timedelta(seconds=62)

    def test_the_delays_grow_and_then_it_gives_up(self, hook, dummy_tasks):
        hook(requests.ConnectionError("down"))
        deployment = builds.schedule_build(reason="Content changed", immediate=True)

        delays = []
        args = [deployment.pk, 0]
        for _ in range(4):
            before = timezone.now()
            count = len(trigger_tasks(dummy_tasks))
            builds.run_deployment(*args)
            if len(trigger_tasks(dummy_tasks)) > count:
                retry = trigger_tasks(dummy_tasks)[-1]
                args = retry.args
                delays.append(round((retry.task.run_after - before).total_seconds() / 60))

        assert delays == [1, 5, 15]
        deployment.refresh_from_db()
        assert deployment.status == Status.ERROR
        assert deployment.finished_at is not None
        assert deployment.message == "The deploy hook call failed 4 times (last: ConnectionError)."

    def test_a_retry_that_succeeds_keeps_every_changed_path(self, home, hook, dummy_tasks):
        hook(requests.ConnectionError("down"))
        standard_page(home, "About")
        deployment = builds.schedule_build(reason="Content changed", immediate=True)
        builds.run_deployment(deployment.pk)
        # Published while the deployment waited to retry: part of the same build.
        standard_page(home, "Team")

        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        builds.run_deployment(deployment.pk, 1)

        deployment.refresh_from_db()
        assert deployment.status == Status.QUEUED
        assert deployment.trigger_attempts == 2
        assert deployment.changed_paths == ["/about/", "/team/"]

    def test_a_stale_task_does_not_cut_the_retry_delay_short(self, hook, dummy_tasks):
        # Scheduled (a debounced task queued), then "Rebuild now" fails and waits to retry.
        hook(requests.ConnectionError("down"))
        deployment = builds.schedule_build(reason="Content changed")
        builds.run_deployment(deployment.pk, 0)
        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))

        # The debounced task fires a minute later, before the retry is due.
        builds.run_deployment(deployment.pk, 0)
        deployment.refresh_from_db()
        assert deployment.status == Status.RETRYING
        assert len(hook.calls) == 1

        # The retry task, queued for the second call, triggers the build.
        builds.run_deployment(*trigger_tasks(dummy_tasks)[-1].args)
        deployment.refresh_from_db()
        assert deployment.status == Status.QUEUED
        assert len(hook.calls) == 2

    def test_a_newer_deployment_replaces_one_waiting_to_retry(self, home, hook, dummy_tasks):
        hook(requests.ConnectionError("down"))
        standard_page(home, "About")
        waiting = builds.schedule_build(reason="Content changed", immediate=True)
        builds.run_deployment(waiting.pk, 0)
        Deployment.objects.filter(pk=waiting.pk).update(full_rebuild=True)
        standard_page(home, "Team")
        newer = builds.schedule_build(reason="More changes")
        assert newer.pk != waiting.pk

        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        builds.run_deployment(newer.pk, 0)

        waiting.refresh_from_db()
        newer.refresh_from_db()
        assert waiting.status == Status.SUPERSEDED
        assert waiting.is_finished
        assert waiting.message == f"Included in a newer deployment (#{newer.pk})."
        assert newer.status == Status.QUEUED
        # Its changes are announced after the newer build, and its full rebuild carries over.
        assert newer.changed_paths == ["/about/", "/team/"]
        assert newer.full_rebuild is True

        # Its retry task finds nothing left to do.
        builds.run_deployment(waiting.pk, 1)
        assert len(hook.calls) == 2

    def test_lost_retries_are_given_up(self):
        deployment = Deployment.objects.create(
            reason="Content changed",
            status=Status.RETRYING,
            triggered_at=timezone.now() - datetime.timedelta(hours=1),
        )
        builds.sync_deployments()
        deployment.refresh_from_db()
        assert deployment.status == Status.ERROR


def pending_deployment(status=Status.QUEUED, **fields):
    return Deployment.objects.create(
        reason="Content changed", status=status, build_uuid=uuid.UUID(BUILD_UUID), **fields
    )


def build_result(status, outcome=None):
    return FakeResponse(body={"result": {"status": status, "build_outcome": outcome}})


class TestSync:
    def test_running_build(self, cloudflare_api):
        responses, calls = cloudflare_api
        responses[BUILD_UUID] = FakeResponse(body={"result": {"status": "running"}})
        deployment = pending_deployment()

        assert builds.sync_deployments() == 1

        deployment.refresh_from_db()
        assert deployment.status == Status.BUILDING
        url, headers = calls[0]
        assert url == (
            f"https://api.cloudflare.com/client/v4/accounts/account-id/builds/builds/{BUILD_UUID}"
        )
        assert headers == {"Authorization": "Bearer api-token"}

    def test_successful_build_runs_the_after_deploy_hook_once(self, cloudflare_api, monkeypatch):
        responses, _ = cloudflare_api
        responses[BUILD_UUID] = FakeResponse(
            body={
                "result": {
                    "status": "stopped",
                    "build_outcome": "success",
                    "stopped_on": "2026-12-14T10:05:00Z",
                }
            }
        )
        succeeded = []
        monkeypatch.setattr(builds, "after_successful_deploy", succeeded.append)
        deployment = pending_deployment(Status.BUILDING)

        builds.sync_deployments()
        builds.sync_deployments()

        deployment.refresh_from_db()
        assert deployment.status == Status.SUCCEEDED
        assert deployment.build_outcome == "success"
        assert deployment.finished_at == datetime.datetime(2026, 12, 14, 10, 5, tzinfo=datetime.UTC)
        assert succeeded == [deployment]

    @pytest.mark.parametrize(
        ("outcome", "status"),
        [("fail", Status.FAILED), ("cancelled", Status.CANCELLED), ("terminated", Status.FAILED)],
    )
    def test_unsuccessful_builds(self, cloudflare_api, outcome, status):
        responses, _ = cloudflare_api
        responses[BUILD_UUID] = FakeResponse(
            body={"result": {"status": "stopped", "build_outcome": outcome}}
        )
        deployment = pending_deployment()
        builds.sync_deployments()
        deployment.refresh_from_db()
        assert deployment.status == status

    def test_unknown_build(self, cloudflare_api):
        responses, _ = cloudflare_api
        responses[BUILD_UUID] = FakeResponse(status_code=404, body={"success": False})
        deployment = pending_deployment()
        builds.sync_deployments()
        deployment.refresh_from_db()
        assert deployment.status == Status.ERROR

    def test_api_errors_leave_the_deployment_pending(self, cloudflare_api):
        responses, _ = cloudflare_api
        responses[BUILD_UUID] = FakeResponse(status_code=503)
        deployment = pending_deployment()
        assert builds.sync_deployments() == 0
        deployment.refresh_from_db()
        assert deployment.status == Status.QUEUED

    def test_without_credentials_nothing_is_fetched(self, settings, monkeypatch):
        settings.CLOUDFLARE_ACCOUNT_ID = ""
        monkeypatch.setattr(builds.requests, "get", pytest.fail)
        pending_deployment()
        assert builds.sync_deployments() == 0

    def test_deployments_stuck_while_triggering_are_given_up(self):
        deployment = Deployment.objects.create(
            reason="Content changed",
            status=Status.TRIGGERING,
            triggered_at=timezone.now() - datetime.timedelta(hours=1),
        )
        builds.sync_deployments()
        deployment.refresh_from_db()
        assert deployment.status == Status.ERROR


class TestFollowing:
    """While a build runs, a task checks it every minute; the timer checks the rest."""

    def test_a_triggered_build_is_checked_a_minute_later(self, hook, cloudflare_api, dummy_tasks):
        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        deployment = builds.schedule_build(reason="Content changed")
        before = timezone.now()

        builds.run_deployment(deployment.pk)

        [check] = sync_tasks(dummy_tasks)
        assert check.args == [deployment.pk]
        delay = check.task.run_after - before
        assert datetime.timedelta(seconds=59) < delay < datetime.timedelta(seconds=62)
        deployment.refresh_from_db()
        assert deployment.followed_until == check.task.run_after + builds.FOLLOW_GRACE

    def test_builds_are_not_followed_without_api_credentials(self, hook, dummy_tasks):
        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        deployment = builds.schedule_build(reason="Content changed")
        builds.run_deployment(deployment.pk)
        assert sync_tasks(dummy_tasks) == []

    def test_backends_that_cannot_defer_leave_builds_to_the_timer(self, hook, cloudflare_api):
        # The immediate backend would check again at once, for as long as the build runs.
        _, calls = cloudflare_api
        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        deployment = builds.schedule_build(reason="Content changed")
        builds.run_deployment(deployment.pk)
        assert calls == []
        assert Deployment.objects.get().status == Status.QUEUED

    def test_a_running_build_is_checked_again(self, cloudflare_api, dummy_tasks):
        responses, calls = cloudflare_api
        responses[BUILD_UUID] = build_result("running")
        deployment = pending_deployment(triggered_at=timezone.now())

        builds.follow_deployment(deployment.pk)

        deployment.refresh_from_db()
        assert deployment.status == Status.BUILDING
        assert len(calls) == 1
        [check] = sync_tasks(dummy_tasks)
        assert check.args == [deployment.pk]

    def test_api_errors_are_retried_a_minute_later(self, cloudflare_api, dummy_tasks):
        responses, _ = cloudflare_api
        responses[BUILD_UUID] = FakeResponse(status_code=503)
        deployment = pending_deployment(triggered_at=timezone.now())
        builds.follow_deployment(deployment.pk)
        assert Deployment.objects.get().status == Status.QUEUED
        assert len(sync_tasks(dummy_tasks)) == 1

    def test_following_stops_when_the_build_finishes(self, cloudflare_api, dummy_tasks):
        responses, _ = cloudflare_api
        responses[BUILD_UUID] = build_result("stopped", "success")
        deployment = pending_deployment(triggered_at=timezone.now())
        builds.follow_deployment(deployment.pk)
        assert Deployment.objects.get().status == Status.SUCCEEDED
        assert sync_tasks(dummy_tasks) == []

    def test_following_gives_up_after_the_timeout(self, cloudflare_api, dummy_tasks):
        responses, _ = cloudflare_api
        responses[BUILD_UUID] = build_result("running")
        triggered = timezone.now() - builds.FOLLOW_TIMEOUT - datetime.timedelta(minutes=1)
        deployment = pending_deployment(triggered_at=triggered)
        builds.follow_deployment(deployment.pk)
        assert Deployment.objects.get().status == Status.BUILDING
        assert sync_tasks(dummy_tasks) == []

    def test_finished_deployments_are_not_checked(self, cloudflare_api, dummy_tasks):
        _, calls = cloudflare_api
        deployment = pending_deployment(Status.SUCCEEDED, triggered_at=timezone.now())
        builds.follow_deployment(deployment.pk)
        assert calls == []
        assert sync_tasks(dummy_tasks) == []

    def test_the_timer_leaves_followed_builds_to_the_worker(self, cloudflare_api):
        responses, calls = cloudflare_api
        responses[BUILD_UUID] = build_result("running")
        later = timezone.now() + datetime.timedelta(minutes=1)
        deployment = pending_deployment(followed_until=later)

        assert builds.sync_deployments(include_followed=False) == 0
        assert calls == []

        Deployment.objects.update(followed_until=timezone.now() - datetime.timedelta(seconds=1))
        assert builds.sync_deployments(include_followed=False) == 1
        deployment.refresh_from_db()
        assert deployment.status == Status.BUILDING

    def test_a_manual_sync_checks_followed_builds_too(self, cloudflare_api):
        responses, _ = cloudflare_api
        responses[BUILD_UUID] = build_result("running")
        pending_deployment(followed_until=timezone.now() + datetime.timedelta(minutes=1))
        assert builds.sync_deployments() == 1

    def test_a_late_result_never_reopens_a_finished_deployment(self, monkeypatch):
        # The worker and the timer checked the same build; the other one recorded it first.
        succeeded = []
        monkeypatch.setattr(builds, "after_successful_deploy", succeeded.append)
        deployment = pending_deployment(Status.BUILDING)
        Deployment.objects.update(status=Status.SUCCEEDED)

        builds.apply_build_result(deployment, {"status": "stopped", "build_outcome": "success"})
        builds.apply_build_result(deployment, {"status": "running"})

        assert Deployment.objects.get().status == Status.SUCCEEDED
        assert succeeded == []


class TestAdmin:
    @pytest.fixture
    def editor(self, django_user_model, client):
        user = django_user_model.objects.create_user(email="editor@example.com", password="pw")
        user.user_permissions.add(Permission.objects.get(codename="access_admin"))
        client.force_login(user)
        return user

    def test_deployments_page_needs_permission(self, editor, client):
        assert client.get("/admin/deployments/").status_code == 302  # redirected with an error

    def test_rebuild_needs_permission(self, editor, client):
        editor.user_permissions.add(Permission.objects.get(codename="view_deployment"))
        assert client.get("/admin/deployments/").status_code == 200
        client.post("/admin/deployments/rebuild/")
        assert not Deployment.objects.exists()

    def test_permitted_users_can_rebuild(self, editor, client):
        editor.user_permissions.add(
            Permission.objects.get(codename="view_deployment"),
            Permission.objects.get(codename="trigger_deployment"),
        )
        response = client.post("/admin/deployments/rebuild/")
        assert response.status_code == 302
        deployment = Deployment.objects.get()
        assert deployment.requested_by == editor

        response = client.post("/admin/deployments/full-rebuild/")
        assert response.status_code == 302
        assert full_rebuild_token() == f"{SERIALIZER_VERSION}:1"

    def test_pages_render(self, admin_client):
        Deployment.objects.create(
            reason="Content changed", status=Status.SUCCEEDED, changed_paths=["/", "/about/"]
        )
        page = admin_client.get("/admin/deployments/")
        assert page.status_code == 200
        assert b"Rebuild now" in page.content
        assert b"Content changed" in page.content
        assert b"2 page addresses changed" in page.content
        dashboard = admin_client.get("/admin/")
        assert b"Website deployment" in dashboard.content


class TestEditorAlerts:
    """Problems with the website reach every editor, not only those who open Deployments."""

    @pytest.fixture
    def editor_client(self, django_user_model, client):
        user = django_user_model.objects.create_user(email="writer@example.com", password="pw")
        user.user_permissions.add(Permission.objects.get(codename="access_admin"))
        client.force_login(user)
        return client

    def test_a_failed_deployment_is_shown_on_every_dashboard(self, editor_client):
        Deployment.objects.create(reason="Content changed", status=Status.SUCCEEDED)
        Deployment.objects.create(
            reason="Page published", status=Status.FAILED, message="Build failed."
        )
        content = editor_client.get("/admin/").content.decode()
        assert "The website was not updated." in content
        assert "Please tell your site administrator." in content

    def test_a_later_success_clears_the_alert(self, editor_client):
        Deployment.objects.create(reason="Page published", status=Status.ERROR)
        Deployment.objects.create(reason="Rebuild", status=Status.SUCCEEDED)
        # Pending deployments say nothing yet about the outcome.
        Deployment.objects.create(reason="Later", status=Status.QUEUED)
        assert "The website was not updated." not in editor_client.get("/admin/").content.decode()

    def test_content_that_cannot_be_serialized_is_shown_until_it_can(
        self, editor_client, admin_client, home, broken_pages
    ):
        page = standard_page(home, "About")
        broken_pages.add(page.pk)
        with pytest.raises(SnapshotError):
            settle()

        for content in (
            editor_client.get("/admin/").content.decode(),
            admin_client.get("/admin/deployments/").content.decode(),
        ):
            assert "The website is not being updated." in content
            assert f'<a href="/admin/pages/{page.pk}/edit/">About</a>' in content
            assert "ValueError: cannot serialize About" in content

        broken_pages.clear()
        settle()
        assert "The website is not being updated." not in (
            editor_client.get("/admin/").content.decode()
        )

    def test_site_wide_content_that_cannot_be_serialized_is_named(
        self, admin_client, home, monkeypatch
    ):
        from headless.serializers import site

        def broken():
            raise KeyError("footer")

        monkeypatch.setattr(site, "serialize_globals", broken)
        mark_dirty([GLOBALS_KEY])
        with pytest.raises(SnapshotError):
            settle()

        content = admin_client.get("/admin/").content.decode()
        assert "Site-wide content (settings, navigation, footer)" in content
        assert "KeyError: &#x27;footer&#x27;" in content

    def test_a_deployment_names_the_content_that_cannot_be_serialized(self, home, broken_pages):
        page = standard_page(home, "About")
        broken_pages.add(page.pk)
        deployment = builds.schedule_build(reason="Content changed")

        with pytest.raises(SnapshotError):
            builds.run_deployment(deployment.pk)

        deployment.refresh_from_db()
        assert deployment.status == Status.ERROR
        assert f"Could not serialize page:{page.pk}: ValueError" in deployment.message

    def test_untracked_builds_say_their_status_is_unknown(self, admin_client, hook):
        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        deployment = builds.schedule_build(reason="Content changed", immediate=True)
        builds.run_deployment(deployment.pk)

        for url in ("/admin/deployments/", "/admin/"):
            content = admin_client.get(url).content.decode()
            assert "Status unknown" in content
            assert "CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN" in content

    def test_tracked_builds_show_their_status(self, admin_client, hook, cloudflare_api):
        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        deployment = builds.schedule_build(reason="Content changed", immediate=True)
        builds.run_deployment(deployment.pk)

        content = admin_client.get("/admin/deployments/").content.decode()
        assert "Status unknown" not in content
        assert "Queued" in content

    def test_skipped_redirects_are_listed(self, admin_client, home):
        from wagtail.contrib.redirects.models import Redirect

        standard_page(home, "About")
        Redirect.objects.create(old_path="/about", redirect_link="https://example.org/")
        redirect = Redirect.objects.create(old_path="/files", redirect_link="ftp://example.org/")

        content = admin_client.get("/admin/deployments/").content.decode()
        assert "Redirects the website ignores" in content
        assert f"/admin/redirects/{redirect.pk}/" in content
        assert "a page always wins over a redirect" in content
        assert "2 redirects cannot be published" in admin_client.get("/admin/").content.decode()
