from django.core.management.base import BaseCommand

from headless.builds import sync_deployments


class Command(BaseCommand):
    help = (
        "Fetch the outcome of every pending frontend build from Cloudflare Workers Builds "
        "now. Builds are normally followed by a task, and by `tick` when nobody follows them."
    )

    def handle(self, *args, **options):
        updated = sync_deployments()
        self.stdout.write(f"{updated} deployments updated.")
