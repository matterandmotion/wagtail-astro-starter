import pytest

from headless.fixtures import DEFAULT_OUTPUT_DIR, generate_fixtures

PAYLOADS = ["manifest.json", "entries.json", "globals.json", "redirects.json"]
FIXTURE_NAMES = [*PAYLOADS, "preview.json", *(f"edge-cases/{name}" for name in PAYLOADS)]


@pytest.mark.django_db
def test_committed_contract_fixtures_match_the_backend_output():
    generated = generate_fixtures()
    assert sorted(generated) == sorted(FIXTURE_NAMES)
    for name in FIXTURE_NAMES:
        committed = (DEFAULT_OUTPUT_DIR / name).read_text(encoding="utf-8")
        assert generated[name] == committed, (
            f"contract/fixtures/{name} is out of date; run "
            "`uv run python manage.py export_contract_fixtures`"
        )
