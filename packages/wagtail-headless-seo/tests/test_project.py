from io import StringIO

import pytest
from django.core.management import call_command

from wagtail_headless_seo.system_checks import settings_app_installed


@pytest.mark.django_db
def test_no_missing_migrations():
    # Exits with an error if the models have changes without a migration.
    call_command(
        "makemigrations",
        "wagtail_headless_seo",
        check=True,
        dry_run=True,
        stdout=StringIO(),
    )


def test_settings_app_check(settings):
    assert settings_app_installed(None) == []
    settings.INSTALLED_APPS = [
        app for app in settings.INSTALLED_APPS if app != "wagtail.contrib.settings"
    ]
    [error] = settings_app_installed(None)
    assert error.id == "wagtail_headless_seo.E001"
