from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from wagtail import hooks
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSet

from core.validators import validate_child_slug

from .models import Person


class PersonViewSet(SnippetViewSet):
    model = Person
    icon = "user"
    menu_label = "People"
    list_display = ["name", "role"]
    search_fields = ["name"]


register_snippet(PersonViewSet)


@hooks.register("before_move_page")
def block_reserved_slug_on_move(request, page, destination):
    try:
        validate_child_slug(page.slug, destination)
    except ValidationError as error:
        for message in error.message_dict["slug"]:
            messages.error(request, message)
        return redirect("wagtailadmin_pages:move", page.id)
    return None
