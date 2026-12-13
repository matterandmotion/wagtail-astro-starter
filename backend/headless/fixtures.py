"""Contract fixtures: real API payloads for the demo content.

The frontend validates these files with its zod schemas in CI, so they must
come from the same code paths as the live API and be reproducible byte for
byte (fixed publication dates, block ids, generation time and settings).
"""

import datetime
import json
from pathlib import Path

from django.conf import settings
from django.test import override_settings

from pages.demo import seed

from .api.views import build_entries, build_manifest
from .dependencies import GLOBALS_KEY, REDIRECTS_KEY
from .models import Snapshot
from .serializers import SCHEMA_VERSION
from .serializers.entries import serialize_entry
from .snapshots import drain, mark_all_dirty

DEFAULT_OUTPUT_DIR = Path(settings.BASE_DIR).parent / "contract" / "fixtures"
GENERATED_AT = datetime.datetime(2026, 12, 14, 10, 0, tzinfo=datetime.UTC)

# Environment-specific values pinned so the output never depends on who runs it.
# The site's status and production URL are seeded settings (pages.demo).
FIXTURE_SETTINGS = {
    "FRONTEND_URL": "https://staging.example.com",
    "CLOUDFLARE_DEPLOY_HOOK_URL": "",
    "TASKS": {"default": {"BACKEND": "django_tasks.backends.dummy.DummyBackend"}},
}


def _preview_payload() -> dict:
    """Preview of an unpublished edit to the about page, through the real preview token flow."""
    from pages.models import StandardPage

    about = StandardPage.objects.get(slug="about")
    about.title = "About us (draft)"
    about.intro = "A draft introduction that is not published yet."
    preview = about.create_page_preview()
    page = StandardPage.get_page_from_preview_token(preview.token)
    return {"schema_version": SCHEMA_VERSION, "entry": serialize_entry(page)}


def generate_fixtures() -> dict[str, str]:
    """Seed the demo content into the current database and render every fixture file.

    Run this against an empty, freshly migrated database (the export command
    creates a throwaway one) so primary keys are the same every time.
    """
    with override_settings(**FIXTURE_SETTINGS):
        seed()
        mark_all_dirty()
        drain(schedule_build=False)
        manifest = build_manifest(generated_at=GENERATED_AT)
        documents = {
            "manifest.json": manifest,
            "entries.json": build_entries([entry["id"] for entry in manifest["entries"]]),
            "globals.json": Snapshot.objects.get(key=GLOBALS_KEY).payload,
            "redirects.json": Snapshot.objects.get(key=REDIRECTS_KEY).payload,
            "preview.json": _preview_payload(),
        }
    return {
        name: json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        for name, document in documents.items()
    }
