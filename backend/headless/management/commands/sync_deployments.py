from django.core.management.base import BaseCommand

from headless.builds import sync_deployments


class Command(BaseCommand):
    help = "Fetch the outcome of pending frontend builds from Cloudflare Workers Builds."

    def handle(self, *args, **options):
        updated = sync_deployments()
        self.stdout.write(f"{updated} deployments updated.")
