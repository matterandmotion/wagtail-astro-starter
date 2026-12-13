import time
from contextlib import contextmanager

from django.core.management.base import BaseCommand, CommandError
from django.db.models.signals import post_save
from wagtail.signal_handlers import disable_reference_index_auto_update

from headless.management.commands.tick import run_due_tasks
from headless.signals import mark_on_save
from headless.snapshots import drain, mark_all_dirty
from pages.benchmark import seed_benchmark
from pages.demo import seed


@contextmanager
def bulk_creation():
    """Skip the per-save work that a bulk load makes pointless.

    Every save would mark snapshots dirty and queue a reference index update;
    seed_benchmark indexes each page once instead, and the snapshots are
    regenerated once at the end.
    """
    post_save.disconnect(dispatch_uid="headless_mark_on_save")
    try:
        with disable_reference_index_auto_update():
            yield
    finally:
        post_save.connect(mark_on_save, dispatch_uid="headless_mark_on_save")


class Command(BaseCommand):
    help = (
        "Add generated pages to the demo site for benchmarks (on a fresh database), "
        "then bring the snapshots and the search index up to date."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--pages",
            type=int,
            default=1000,
            help="Standard pages and articles to create (default: %(default)s).",
        )

    def handle(self, *args, pages: int, **options):
        if pages < 1:
            raise CommandError("--pages must be at least 1.")
        seed()
        started = time.monotonic()
        reported = 0

        def progress(created):
            nonlocal reported
            if created - reported >= 500:
                reported = created
                self.stdout.write(f"  {created} pages ({time.monotonic() - started:.0f} s)")

        try:
            with bulk_creation():
                created = seed_benchmark(pages, progress=progress)
        except ValueError as error:
            raise CommandError(str(error)) from error
        seeded = time.monotonic()
        mark_all_dirty()
        drain(schedule_build=False)
        drained = time.monotonic()
        # The search index updates the page saves queued, as the task worker would.
        run_due_tasks()
        self.stdout.write(
            self.style.SUCCESS(
                f"Created {created} pages in {seeded - started:.0f} s, snapshots in "
                f"{drained - seeded:.0f} s, queued tasks in {time.monotonic() - drained:.0f} s."
            )
        )
