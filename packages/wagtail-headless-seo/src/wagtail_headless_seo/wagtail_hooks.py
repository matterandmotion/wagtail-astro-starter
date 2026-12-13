from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import include, path, reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from wagtail import hooks
from wagtail.admin.menu import MenuItem
from wagtail.models import Site

from . import admin_urls
from .models.settings import MENU_ORDER, SiteStatus, SiteStatusSettings
from .widgets import ADMIN_CSS


@hooks.register("register_admin_urls")
def register_admin_urls():
    return [
        path("headless-seo/", include(admin_urls, namespace="wagtail_headless_seo"))
    ]


class GoLiveMenuItem(MenuItem):
    def is_shown(self, request):
        return SiteStatusSettings.get_permission_policy().user_has_permission(
            request.user, "change"
        )


@hooks.register("register_settings_menu_item")
def register_go_live_menu_item():
    return GoLiveMenuItem(
        _("Go-live checklist"),
        reverse("wagtail_headless_seo:go_live"),
        icon_name="clipboard-list",
        order=MENU_ORDER + 4,
    )


@hooks.register("insert_global_admin_css")
def admin_css():
    return format_html('<link rel="stylesheet" href="{}">', static(ADMIN_CSS))


@hooks.register("insert_global_admin_js")
def staging_banner():
    # The hook gets no request and also runs on the login page, so the banner names
    # no sites: a site that has not launched may not be public yet.
    # Sites without a SiteStatusSettings row are in staging: it is the default.
    staging_count = Site.objects.exclude(
        sitestatussettings__status=SiteStatus.LIVE
    ).count()
    if not staging_count:
        return ""
    return render_to_string(
        "wagtail_headless_seo/admin/staging_banner.html",
        {
            "staging_count": staging_count,
            "multiple_sites": Site.objects.count() > 1,
            "checklist_url": reverse("wagtail_headless_seo:go_live"),
        },
    )
