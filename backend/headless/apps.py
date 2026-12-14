from django.apps import AppConfig


class HeadlessConfig(AppConfig):
    name = "headless"
    verbose_name = "Headless delivery"

    def ready(self):
        from wagtail.contrib.settings.registry import registry as settings_registry
        from wagtail.hooks import search_for_hooks
        from wagtail.models import ReferenceIndex

        from . import checks, forms_intake, signals  # noqa: F401

        # Index references from settings (menus, policy links, footer text) so
        # changes to the pages and media they use reach `globals`.
        for model in settings_registry:
            ReferenceIndex.register_model(model)

        # Snippets registered in wagtail_hooks.py only join the reference index
        # once those modules are imported, which otherwise happens lazily on
        # the first admin request. Import them now so the task worker indexes
        # snippet references too.
        search_for_hooks()
