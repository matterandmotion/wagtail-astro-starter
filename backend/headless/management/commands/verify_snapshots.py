import logging

from django.core.management.base import BaseCommand

from headless.snapshots import drain, mark_all_dirty

logger = logging.getLogger("headless.verify")


class Command(BaseCommand):
    help = (
        "Re-serialize everything and compare with the stored snapshots (nightly). "
        "Drift is fixed, logged and triggers a build."
    )

    def handle(self, *args, **options):
        mark_all_dirty()
        drifted = drain(reason="Nightly check repaired outdated snapshots")
        if drifted:
            logger.warning(
                "Snapshot drift repaired for %d keys: %s", len(drifted), ", ".join(drifted)
            )
            self.stdout.write(self.style.WARNING(f"Repaired {len(drifted)} drifted snapshots."))
        else:
            self.stdout.write(self.style.SUCCESS("All snapshots are up to date."))
