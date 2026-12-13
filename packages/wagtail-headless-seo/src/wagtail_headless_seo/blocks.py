from django import forms
from django.utils.translation import gettext_lazy as _
from wagtail import blocks

# schema.org dayOfWeek values.
DAYS_OF_WEEK = [
    ("Monday", _("Monday")),
    ("Tuesday", _("Tuesday")),
    ("Wednesday", _("Wednesday")),
    ("Thursday", _("Thursday")),
    ("Friday", _("Friday")),
    ("Saturday", _("Saturday")),
    ("Sunday", _("Sunday")),
]


class OpeningHoursBlock(blocks.StructBlock):
    days = blocks.MultipleChoiceBlock(
        choices=DAYS_OF_WEEK,
        widget=forms.CheckboxSelectMultiple,
        label=_("Days"),
    )
    opens = blocks.TimeBlock(label=_("Opens"))
    closes = blocks.TimeBlock(
        label=_("Closes"),
        help_text=_("A time earlier than the opening time means past midnight."),
    )

    class Meta:
        icon = "time"
        label = _("Opening hours")
