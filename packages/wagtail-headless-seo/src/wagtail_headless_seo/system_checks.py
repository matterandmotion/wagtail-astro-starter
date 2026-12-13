from django.apps import apps
from django.core import checks


@checks.register()
def settings_app_installed(app_configs, **kwargs):
    # The settings models are edited through wagtail.contrib.settings' views; without
    # the app they would exist in the database but never appear in the admin.
    if apps.is_installed("wagtail.contrib.settings"):
        return []
    return [
        checks.Error(
            "wagtail_headless_seo requires 'wagtail.contrib.settings' in "
            "INSTALLED_APPS.",
            id="wagtail_headless_seo.E001",
        )
    ]
