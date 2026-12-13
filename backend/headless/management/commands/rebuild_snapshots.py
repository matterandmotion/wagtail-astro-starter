from django.core.management.base import BaseCommand

from headless.snapshots import drain, mark_all_dirty


class Command(BaseCommand):
    help = "Regenerate every snapshot (run on deploy); schedules a build if anything changed."

    def add_arguments(self, parser):
        parser.add_argument(
            "--no-build",
            action="store_true",
            help="Do not schedule a build even if output changed.",
        )

    def handle(self, *args, no_build: bool, **options):
        mark_all_dirty()
        changed = drain(schedule_build=not no_build, reason="Snapshots rebuilt after deploy")
        self.stdout.write(f"Snapshots rebuilt; {len(changed)} changed.")
