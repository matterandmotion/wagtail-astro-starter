"""Live previews for the page editor: a search result and a social media card.

They show what ``page_seo()`` would produce from the current form values, so the
fallback rules (title template, default description, default share image) are
visible while editing. The server renders the initial state; ``seo-admin.js``
updates it as the editor types.
"""

import json

from django.utils.translation import gettext_lazy as _
from wagtail.admin.panels import Panel

from .widgets import ADMIN_CSS, ADMIN_JS

# Preview inputs: preview key -> form field name.
PREVIEW_FIELDS = {
    "title": "title",
    "slug": "slug",
    "seoTitle": "seo_title",
    "searchDescription": "search_description",
    "socialTitle": "social_title",
    "socialDescription": "social_description",
    "socialImage": "social_image",
}


class SeoPreviewPanel(Panel):
    template = ""
    default_heading = ""

    def __init__(self, heading="", **kwargs):
        super().__init__(heading=heading or self.default_heading, **kwargs)

    class BoundPanel(Panel.BoundPanel):
        class Media:
            js = [ADMIN_JS]
            css = {"all": [ADMIN_CSS]}

        @property
        def template_name(self):
            return self.panel.template

        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            context.update(preview_context(self.instance, self.form, self.request))
            return context


class SearchPreviewPanel(SeoPreviewPanel):
    template = "wagtail_headless_seo/panels/search_preview.html"
    default_heading = _("Search result preview")


class SocialPreviewPanel(SeoPreviewPanel):
    template = "wagtail_headless_seo/panels/social_preview.html"
    default_heading = _("Social media preview")


def preview_context(page, form, request):
    # Imported here: panels are imported by the models module.
    from wagtail.models import Site

    from .models.settings import SeoSettings, load_settings
    from .paths import page_path
    from .resolve import default_site, production_origin, site_for_page, site_name
    from .serializers import (
        resolve_description,
        resolve_og_image,
        resolve_social_title,
        resolve_title,
    )

    parent = getattr(form, "parent_page", None)
    if page.pk is not None:
        site = site_for_page(page)
    elif parent is not None:
        site = site_for_page(parent)
    else:
        site = Site.find_for_request(request) or default_site()
    seo_settings = load_settings(SeoSettings, site)
    origin = production_origin(site)

    is_home = page.pk is not None and page.pk == site.root_page_id
    if is_home:
        parent_path, path = "", "/"
    else:
        parent = parent or (page.get_parent() if page.pk else None)
        parent_path = (page_path(parent, site) if parent else None) or "/"
        path = f"{parent_path}{page.slug}/" if page.slug else parent_path

    title_template = seo_settings.title_template
    if is_home:
        title_template = seo_settings.home_title_template or title_template
    fallback_description = (
        page.get_seo_description_fallback() or seo_settings.default_description
    ).strip()
    fallback_image = page.get_seo_image() or seo_settings.default_share_image
    og_image = resolve_og_image(page, seo_settings=seo_settings)

    return {
        "origin": origin,
        "display_url": display_url(origin, path),
        "site_name": site_name(site),
        "title_template": title_template,
        "is_home": is_home,
        "parent_path": parent_path,
        "title": resolve_title(page, site=site, seo_settings=seo_settings),
        "description": resolve_description(page, seo_settings=seo_settings),
        "fallback_description": fallback_description,
        "social_title": resolve_social_title(page),
        "social_description": (page.social_description or "").strip()
        or resolve_description(page, seo_settings=seo_settings),
        "image_url": og_image.file.url if og_image else "",
        "fallback_image_url": fallback_image.file.url if fallback_image else "",
        "host": host(origin),
        "fields_json": json.dumps(
            {
                key: form[name].auto_id
                for key, name in PREVIEW_FIELDS.items()
                if name in form.fields
            }
        ),
    }


def host(origin):
    return origin.split("://", 1)[-1]


def display_url(origin, path):
    """``www.example.com › about › team``, the way search results show a URL."""
    return " › ".join([host(origin), *(part for part in path.split("/") if part)])
