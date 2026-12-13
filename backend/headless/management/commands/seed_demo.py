from django.core.management.base import BaseCommand
from django.db import transaction

from headless.snapshots import drain, mark_all_dirty
from pages.demo import seed


class Command(BaseCommand):
    help = "Create the demo content (idempotent) and bring the snapshots up to date."

    def handle(self, *args, **options):
        with transaction.atomic():
            seed()
        mark_all_dirty()
        changed = drain(schedule_build=False)
        self.stdout.write(
            self.style.SUCCESS(f"Demo content ready ({len(changed)} snapshots updated).")
        )
