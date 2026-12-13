from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class WagtailHeadlessSeoConfig(AppConfig):
    name = "wagtail_headless_seo"
    label = "wagtail_headless_seo"
    verbose_name = _("Headless SEO")
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import system_checks  # noqa: F401  (registers the checks)
