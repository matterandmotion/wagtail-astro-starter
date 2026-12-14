from django.core.management.base import BaseCommand
from django.db import transaction

from headless.management.commands.tick import run_due_tasks
from headless.snapshots import drain, mark_all_dirty
from pages.demo import seed


class Command(BaseCommand):
    help = "Create the demo content (idempotent) and bring the snapshots up to date."

    def handle(self, *args, **options):
        with transaction.atomic():
            seed()
        mark_all_dirty()
        changed = drain(schedule_build=False)
        # Saving the demo content queued reference index updates. Without a task
        # worker running they would wait, and until they run Wagtail's usage
        # counts are empty and changes to a person, image or snippet do not
        # reach the pages that show it.
        run_due_tasks()
        self.stdout.write(
            self.style.SUCCESS(f"Demo content ready ({len(changed)} snapshots updated).")
        )
