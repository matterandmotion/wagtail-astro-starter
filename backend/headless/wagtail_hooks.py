from django.contrib.auth.models import Permission
from django.urls import path, reverse
from wagtail import hooks
from wagtail.admin.menu import MenuItem

from . import admin_views, go_live


class DeploymentsMenuItem(MenuItem):
    def is_shown(self, request):
        return request.user.has_perm(admin_views.VIEW_PERMISSION)


class FormReviewMenuItem(MenuItem):
    def is_shown(self, request):
        return request.user.has_perm(admin_views.VIEW_INTAKE_PERMISSION)


@hooks.register("register_admin_urls")
def register_admin_urls():
    return [
        path("deployments/", admin_views.DeploymentsView.as_view(), name="headless_deployments"),
        path("deployments/rebuild/", admin_views.rebuild_now, name="headless_rebuild"),
        path("deployments/full-rebuild/", admin_views.full_rebuild, name="headless_full_rebuild"),
        path(
            "form-submissions-to-review/",
            admin_views.FormReviewView.as_view(),
            name="headless_form_review",
        ),
        path(
            "form-submissions-to-review/<uuid:submission_id>/reviewed/",
            admin_views.mark_reviewed,
            name="headless_form_review_done",
        ),
    ]


@hooks.register("register_admin_menu_item")
def register_deployments_menu_item():
    return DeploymentsMenuItem(
        "Deployments", reverse("headless_deployments"), icon_name="upload", order=900
    )


@hooks.register("register_reports_menu_item")
def register_form_review_menu_item():
    return FormReviewMenuItem(
        "Form submissions to review",
        reverse("headless_form_review"),
        name="form-submissions-to-review",
        icon_name="form",
        order=1300,
    )


@hooks.register("register_permissions")
def register_headless_permissions():
    return Permission.objects.filter(
        content_type__app_label="headless",
        codename__in=[
            "view_deployment",
            "trigger_deployment",
            "view_formintake",
            "change_formintake",
        ],
    )


@hooks.register("construct_homepage_panels")
def add_dashboard_panels(request, panels):
    panels.append(admin_views.WebsiteAlertsPanel(request.user))
    if request.user.has_perm(admin_views.VIEW_PERMISSION):
        panels.append(admin_views.LastDeploymentPanel())


hooks.register("register_seo_go_live_check", go_live.starter_checks)
