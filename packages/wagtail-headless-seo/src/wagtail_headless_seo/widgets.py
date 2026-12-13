"""Form widgets with a live character counter.

The counts are guidance, not limits: search engines truncate by pixel width, so a
title a little over the recommendation can still fit, and editors may knowingly go
over.
"""

from django.forms.widgets import TextInput
from django.utils.translation import gettext_lazy as _
from wagtail.admin.widgets import AdminAutoHeightTextInput

ADMIN_JS = "wagtail_headless_seo/seo-admin.js"
ADMIN_CSS = "wagtail_headless_seo/seo-admin.css"


# {count} and {max} are filled in by Python for the first render and by the
# headless-seo-count controller while typing.
COUNT_LABEL = _("{count} of about {max} characters")
OVER_COUNT_LABEL = _("{count} characters: more than about {max}, may be cut off")


class CharacterCountMixin:
    template_name = "wagtail_headless_seo/widgets/character_count.html"

    def __init__(self, attrs=None, *, recommended):
        self.recommended = recommended
        super().__init__(attrs)

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        widget_attrs = context["widget"]["attrs"]
        count_id = f"{widget_attrs.get('id', name)}-count"
        described_by = widget_attrs.get("aria-describedby", "").split()
        widget_attrs["aria-describedby"] = " ".join([*described_by, count_id])
        widget_attrs["data-headless-seo-count-target"] = "input"
        widget_attrs["data-action"] = " ".join(
            filter(None, [widget_attrs.get("data-action"), "headless-seo-count#update"])
        )
        count = len(context["widget"]["value"] or "")
        over = count > self.recommended
        context.update(
            count_id=count_id,
            recommended=self.recommended,
            over=over,
            label=str(COUNT_LABEL),
            over_label=str(OVER_COUNT_LABEL),
            initial_label=str(OVER_COUNT_LABEL if over else COUNT_LABEL).format(
                count=count, max=self.recommended
            ),
        )
        context["input_template_name"] = super().template_name
        return context

    class Media:
        js = [ADMIN_JS]
        css = {"all": [ADMIN_CSS]}


class CharacterCountTextInput(CharacterCountMixin, TextInput):
    pass


class CharacterCountTextarea(CharacterCountMixin, AdminAutoHeightTextInput):
    pass
