from django.core import checks


@checks.register()
def check_serializers_cover_content(app_configs, **kwargs):
    """Fail when a page type or body block has no serializer: it would never reach the site."""
    from wagtail.models import get_page_models

    from pages.blocks import BodyBlock
    from pages.models import BasePage

    from .serializers.blocks import BLOCK_SERIALIZERS
    from .serializers.pages import PAGE_SERIALIZERS

    errors = []
    for model in get_page_models():
        if issubclass(model, BasePage):
            if model not in PAGE_SERIALIZERS:
                errors.append(
                    checks.Error(
                        f"{model._meta.label} has no headless page serializer.",
                        hint="Add a PageSerializer for it to headless/serializers/pages.py.",
                        obj=model,
                        id="headless.E001",
                    )
                )
        elif model.is_creatable:
            errors.append(
                checks.Error(
                    f"{model._meta.label} does not inherit from pages.models.BasePage, "
                    "so its pages would never reach the frontend.",
                    obj=model,
                    id="headless.E002",
                )
            )
    for name in BodyBlock.base_blocks:
        if name not in BLOCK_SERIALIZERS:
            errors.append(
                checks.Error(
                    f"Body block {name!r} has no headless serializer.",
                    hint="Add it to BLOCK_SERIALIZERS in headless/serializers/blocks.py.",
                    id="headless.E003",
                )
            )
    return errors
