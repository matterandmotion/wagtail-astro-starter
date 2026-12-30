"""The nightly cleanup of task results: the command the verify unit runs after verification.

Run from the unit template itself, so an upgrade of django-tasks-db that
changes the command's arguments fails here rather than every night.
"""

import shlex
from datetime import timedelta
from pathlib import Path

import pytest
from django.core.management import call_command
from django.utils import timezone
from django_tasks import TaskResultStatus
from django_tasks_db.models import DBTaskResult

from headless.tasks import process_dirty_snapshots

VERIFY_UNIT = Path(__file__).resolve().parents[2] / "ops/site/templates/systemd/verify.service"

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def db_tasks(settings):
    settings.TASKS = {"default": {"BACKEND": "django_tasks_db.DatabaseBackend"}}


def cleanup_command() -> list[str]:
    """The management command and arguments of the unit's prune_db_task_results line."""
    [line] = [
        line
        for line in VERIFY_UNIT.read_text(encoding="utf-8").splitlines()
        if line.startswith("ExecStart=") and "prune_db_task_results" in line
    ]
    words = shlex.split(line)
    return words[words.index("manage.py") + 1 :]


def task_result(status, *, finished_days_ago=None, queue_name="default"):
    now = timezone.now()
    return DBTaskResult.objects.create(
        status=status,
        finished_at=None if finished_days_ago is None else now - timedelta(days=finished_days_ago),
        args_kwargs={"args": [], "kwargs": {}},
        task_path=process_dirty_snapshots.module_path,
        backend_name="default",
        queue_name=queue_name,
        run_after=now,
    )


def test_only_results_finished_more_than_two_weeks_ago_are_deleted():
    task_result(TaskResultStatus.SUCCESSFUL, finished_days_ago=15)
    task_result(TaskResultStatus.FAILED, finished_days_ago=15, queue_name="other")
    kept = {
        task_result(TaskResultStatus.SUCCESSFUL, finished_days_ago=13).pk,
        task_result(TaskResultStatus.FAILED, finished_days_ago=13).pk,
        task_result(TaskResultStatus.READY).pk,
        task_result(TaskResultStatus.RUNNING).pk,
    }

    name, *args = cleanup_command()
    call_command(name, *args, verbosity=0)

    assert set(DBTaskResult.objects.values_list("pk", flat=True)) == kept
