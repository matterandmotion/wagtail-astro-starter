"""`manage.py tick`: scheduled publishing, due tasks and unfollowed builds in one process.

The task queue is the real database backend here, so these tests commit (the
worker claims tasks in transactions of its own).
"""

import datetime
import io
import os
import signal
import uuid

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone
from django_tasks import TaskResultStatus, task
from django_tasks_db.models import DBTaskResult
from wagtail.models import Page

from headless import builds
from headless.models import Deployment, Snapshot
from headless.tasks import process_dirty_snapshots, sync_deployment, trigger_build
from pages.models import StandardPage

from .conftest import BUILD_UUID, FakeResponse, add_page

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

Status = Deployment.Status


@pytest.fixture(autouse=True)
def db_tasks(settings):
    settings.TASKS = {"default": {"BACKEND": "django_tasks_db.DatabaseBackend"}}


@pytest.fixture
def offline(monkeypatch):
    """Fail the test on any request to Cloudflare."""
    monkeypatch.setattr(builds.requests, "get", pytest.fail)
    monkeypatch.setattr(builds.requests, "post", pytest.fail)


def tick() -> str:
    out = io.StringIO()
    call_command("tick", stdout=out)
    return out.getvalue()


def queued(task_function):
    return DBTaskResult.objects.filter(task_path=task_function.module_path)


@task()
def stop_meanwhile():
    """A task during which systemd stops the tick (a deploy, a shutdown)."""
    os.kill(os.getpid(), signal.SIGTERM)


def test_does_nothing_quietly_when_nothing_is_due(offline, django_assert_max_num_queries):
    with django_assert_max_num_queries(10):
        assert tick() == ""


def test_publishes_scheduled_pages_and_runs_the_tasks_this_queues(home, offline):
    page = add_page(home, StandardPage(title="Later", slug="later"), publish=False)
    page.go_live_at = timezone.now() + datetime.timedelta(hours=1)
    revision = page.save_revision()
    revision.publish()
    # An hour later:
    revision.refresh_from_db()
    revision.approved_go_live_at = timezone.now() - datetime.timedelta(minutes=1)
    revision.content["go_live_at"] = revision.approved_go_live_at.isoformat()
    revision.save(update_fields=["approved_go_live_at", "content"])
    assert not Page.objects.get(pk=page.pk).live

    tick()

    page.refresh_from_db()
    assert page.live
    assert Snapshot.objects.filter(key=f"page:{page.pk}").exists()
    assert not DBTaskResult.objects.ready().exists()
    # The build trigger waits out its debounce delay, until a later tick.
    [trigger] = queued(trigger_build)
    assert trigger.status == TaskResultStatus.READY
    assert trigger.run_after > timezone.now()


def test_a_stop_request_finishes_the_task_in_hand_and_skips_the_rest(monkeypatch):
    def unexpected(**kwargs):
        pytest.fail("the deployment sync ran after a stop request")

    monkeypatch.setattr("headless.management.commands.tick.sync_deployments", unexpected)
    stop_meanwhile.using(priority=10).enqueue()
    process_dirty_snapshots.enqueue()
    handler = signal.getsignal(signal.SIGTERM)

    tick()

    assert queued(stop_meanwhile).get().status == TaskResultStatus.SUCCESSFUL
    assert queued(process_dirty_snapshots).get().status == TaskResultStatus.READY
    assert signal.getsignal(signal.SIGTERM) == handler


def test_a_failing_step_does_not_stop_the_others_but_fails_the_run(
    monkeypatch, cloudflare_api, caplog
):
    def broken(*args, **kwargs):
        raise RuntimeError("a revision that cannot be published")

    monkeypatch.setattr("headless.management.commands.tick.call_command", broken)
    responses, calls = cloudflare_api
    responses[BUILD_UUID] = FakeResponse(body={"result": {"status": "running"}})
    Deployment.objects.create(
        reason="Content changed", status=Status.QUEUED, build_uuid=uuid.UUID(BUILD_UUID)
    )
    process_dirty_snapshots.enqueue()

    with pytest.raises(CommandError, match="Scheduled publishing failed"):
        tick()

    assert "a revision that cannot be published" in caplog.text
    assert queued(process_dirty_snapshots).get().status == TaskResultStatus.SUCCESSFUL
    assert len(calls) == 1


class TestBuildChecks:
    @pytest.fixture
    def triggered(self, hook, cloudflare_api):
        """A triggered build whose first check is queued; returns the API's calls."""
        responses, calls = cloudflare_api
        responses[BUILD_UUID] = FakeResponse(body={"result": {"status": "running"}})
        hook(FakeResponse(body={"success": True, "result": {"build_uuid": BUILD_UUID}}))
        builds.run_deployment(builds.schedule_build(reason="Content changed").pk)
        return calls

    def test_builds_whose_check_is_queued_are_left_alone(self, triggered):
        tick()
        assert triggered == []

    def test_due_checks_run_and_each_build_is_checked_once(self, triggered):
        # A sleeping backend: the check fell due and its grace period passed.
        past = timezone.now() - datetime.timedelta(seconds=1)
        queued(sync_deployment).update(run_after=past)
        Deployment.objects.update(followed_until=past)

        tick()

        assert len(triggered) == 1
        assert Deployment.objects.get().status == Status.BUILDING
        done, upcoming = queued(sync_deployment).order_by("enqueued_at")
        assert done.status == TaskResultStatus.SUCCESSFUL
        assert upcoming.status == TaskResultStatus.READY

    def test_builds_nobody_follows_are_checked(self, cloudflare_api):
        responses, calls = cloudflare_api
        responses[BUILD_UUID] = FakeResponse(body={"result": {"status": "running"}})
        Deployment.objects.create(
            reason="Content changed", status=Status.QUEUED, build_uuid=uuid.UUID(BUILD_UUID)
        )

        assert tick() == "1 deployments updated.\n"
        assert len(calls) == 1
        assert Deployment.objects.get().status == Status.BUILDING
