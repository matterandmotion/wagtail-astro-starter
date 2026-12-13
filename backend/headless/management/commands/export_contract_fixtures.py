import tempfile
from pathlib import Path

from django.core.management.base import BaseCommand
from django.test import override_settings
from django.test.utils import setup_databases, teardown_databases

from headless.fixtures import DEFAULT_OUTPUT_DIR, generate_fixtures


class Command(BaseCommand):
    help = (
        "Generate the contract fixtures from the demo content in a throwaway database "
        "and write them to contract/fixtures/."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            type=Path,
            default=DEFAULT_OUTPUT_DIR,
            help="Directory to write the JSON files to (default: %(default)s).",
        )

    def handle(self, *args, output: Path, **options):
        # A fresh test database and media directory make ids and file names
        # identical on every run, whatever the local database contains.
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            databases = setup_databases(
                verbosity=0, interactive=False, aliases={"default"}, serialized_aliases=set()
            )
            try:
                files = generate_fixtures()
            finally:
                teardown_databases(databases, verbosity=0)

        for name, content in files.items():
            path = output / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            self.stdout.write(f"Wrote {path}")
