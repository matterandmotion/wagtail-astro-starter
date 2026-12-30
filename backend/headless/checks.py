from django.core import checks


@checks.register()
def check_serializers_cover_content(app_configs, **kwargs):
    """Fail when a page type, or a block in a page's StreamField, has no serializer.

    Such content would never reach the site. Every StreamField of a page is
    serialized block by block through BLOCK_SERIALIZERS (`stream_blocks()`);
    settings serialize their own fixed blocks (headless.serializers.site).
    """
    from wagtail.fields import StreamField
    from wagtail.models import get_page_models

    from pages.models import BasePage

    from .serializers.blocks import BLOCK_SERIALIZERS
    from .serializers.pages import PAGE_SERIALIZERS

    errors = []
    # Block name -> the fields that use it, each named once however many page types inherit it.
    unserialized_blocks: dict[str, set[str]] = {}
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
            for field in model._meta.get_fields():
                if isinstance(field, StreamField):
                    for name in field.stream_block.child_blocks:
                        if name not in BLOCK_SERIALIZERS:
                            unserialized_blocks.setdefault(name, set()).add(
                                f"{field.model._meta.label}.{field.name}"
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
    for name, fields in sorted(unserialized_blocks.items()):
        errors.append(
            checks.Error(
                f"Block {name!r} (in {', '.join(sorted(fields))}) has no headless serializer.",
                hint="Add it to BLOCK_SERIALIZERS in headless/serializers/blocks.py.",
                id="headless.E003",
            )
        )
    return errors
