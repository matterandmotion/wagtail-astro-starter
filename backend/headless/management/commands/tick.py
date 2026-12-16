import logging
import signal
from contextlib import contextmanager

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django_tasks import DEFAULT_TASK_BACKEND_ALIAS, task_backends
from django_tasks.utils import get_random_id
from django_tasks_db import DatabaseBackend

# django-tasks-db has no public API for running tasks in-process; this is the
# worker its db_worker command runs.
from django_tasks_db.management.commands.db_worker import Worker

from headless.builds import sync_deployments

logger = logging.getLogger("headless.tick")

# The signals the worker handles (Windows has no SIGQUIT).
STOP_SIGNALS = tuple(
    getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGQUIT") if hasattr(signal, name)
)


def run_due_tasks() -> bool:
    """Run every task that is due, like `db_worker --batch`; False if asked to stop meanwhile."""
    if not isinstance(task_backends[DEFAULT_TASK_BACKEND_ALIAS], DatabaseBackend):
        return True  # tasks run elsewhere (immediately, in tests); none wait in the database
    worker = Worker(
        queue_names=["*"],
        interval=0,
        batch=True,
        backend_name=DEFAULT_TASK_BACKEND_ALIAS,
        startup_delay=False,
        max_tasks=None,
        worker_id=get_random_id(),
        excluded_queue_names=[],
    )
    # As with db_worker, a stop request lets the task in hand finish.
    previous = {signum: signal.getsignal(signum) for signum in STOP_SIGNALS}
    worker.configure_signals()
    try:
        worker.run()
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    return worker.running


class Command(BaseCommand):
    help = (
        "Publish scheduled pages, run the tasks that are due, then check the frontend "
        "builds no task follows. The tick timer runs this every few minutes."
    )

    def handle(self, *args, **options):
        failed = []

        # Every step runs even if an earlier one failed: a page that cannot be
        # published must not stop builds from being triggered and tracked.
        @contextmanager
        def step(name):
            try:
                yield
            except Exception:
                logger.exception("%s failed", name)
                failed.append(name)

        with step("Scheduled publishing"):
            # Wagtail's own command, so publishing and expiry work as documented;
            # the snapshot updates they queue run in the next step.
            call_command("publish_scheduled", stdout=self.stdout, stderr=self.stderr)
        stopped = False
        with step("Running due tasks"):
            stopped = not run_due_tasks()
        if not stopped:
            with step("Checking builds"):
                if updated := sync_deployments(include_followed=False):
                    self.stdout.write(f"{updated} deployments updated.")
        if failed:
            raise CommandError(f"{', '.join(failed)} failed; see the log above.")
