from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView
from wagtail.admin.ui.components import Component
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.models import Page

from .builds import builds_are_tracked, request_full_rebuild, schedule_build
from .dependencies import GLOBALS_KEY, REDIRECTS_KEY, page_id_from_key
from .models import Deployment, DirtyKey, FormIntake
from .serializers.pages import forms_with_unusable_addresses
from .serializers.redirects import skipped_redirects

VIEW_PERMISSION = "headless.view_deployment"
TRIGGER_PERMISSION = "headless.trigger_deployment"
VIEW_INTAKE_PERMISSION = "headless.view_formintake"
REVIEW_INTAKE_PERMISSION = "headless.change_formintake"
RECENT_DEPLOYMENTS = 50
LISTED_INTAKES = 200
# How the admin names snapshot keys that are not pages.
KEY_LABELS = {
    GLOBALS_KEY: "Site-wide content (settings, navigation, footer)",
    REDIRECTS_KEY: "Redirects",
}


def _require(request, permission: str) -> None:
    if not request.user.has_perm(permission):
        raise PermissionDenied


def build_tracking_problem() -> str:
    """Why triggered builds never show an outcome, or "" when they do."""
    if not settings.CLOUDFLARE_DEPLOY_HOOK_URL or builds_are_tracked():
        return ""
    return (
        "Build results are not tracked: CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN "
        "are not set in the backend's environment. Deployments stay Queued whether "
        "the build succeeded or failed; look at the build history of the site's "
        "Worker in Cloudflare."
    )


def latest_failed_deployment() -> Deployment | None:
    """The latest deployment with an outcome, if that outcome is a failure."""
    latest = Deployment.objects.filter(status__in=Deployment.OUTCOME_STATUSES).first()
    return latest if latest is not None and latest.status in Deployment.FAILED_STATUSES else None


def serialization_failures() -> list[dict]:
    """Content that could not be serialized, oldest failure first.

    Each such key stops every drain, so the website gets no change at all
    until it is fixed (headless.snapshots).
    """
    failing = list(
        DirtyKey.objects.filter(failing_since__isnull=False)
        .order_by("failing_since", "key")
        .values_list("key", "error", "failing_since")
    )
    page_ids = [page_id_from_key(key) for key, _, _ in failing]
    pages = Page.objects.in_bulk([page_id for page_id in page_ids if page_id is not None])
    return [
        {
            "page": pages.get(page_id),
            "label": KEY_LABELS.get(key, key),
            "error": error,
            "failing_since": failing_since,
        }
        for (key, error, failing_since), page_id in zip(failing, page_ids, strict=True)
    ]


class DeploymentsView(WagtailAdminTemplateMixin, TemplateView):
    template_name = "headless/admin/deployments.html"
    page_title = "Deployments"
    header_icon = "upload"

    def dispatch(self, request, *args, **kwargs):
        _require(request, VIEW_PERMISSION)
        return super().dispatch(request, *args, **kwargs)

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["deployments"] = Deployment.objects.select_related("requested_by")[
            :RECENT_DEPLOYMENTS
        ]
        context["can_trigger"] = self.request.user.has_perm(TRIGGER_PERMISSION)
        context["serialization_failures"] = serialization_failures()
        context["tracking_problem"] = build_tracking_problem()
        context["pending_statuses"] = Deployment.PENDING_STATUSES
        context["skipped_redirects"] = skipped_redirects()
        context["can_edit_redirects"] = self.request.user.has_perm(
            "wagtailredirects.change_redirect"
        )
        context["unusable_addresses"] = forms_with_unusable_addresses()
        return context


@require_POST
def rebuild_now(request):
    _require(request, TRIGGER_PERMISSION)
    schedule_build(reason="Rebuild requested in the admin", user=request.user, immediate=True)
    messages.success(request, "A rebuild of the website has been requested.")
    return redirect("headless_deployments")


@require_POST
def full_rebuild(request):
    _require(request, TRIGGER_PERMISSION)
    request_full_rebuild(user=request.user)
    messages.success(request, "A full rebuild of the website has been requested.")
    return redirect("headless_deployments")


class FormReviewView(WagtailAdminTemplateMixin, TemplateView):
    """Form submissions stored although the form had changed or gone (see headless.forms_intake)."""

    template_name = "headless/admin/form_review.html"
    page_title = "Form submissions to review"
    header_icon = "form"

    def dispatch(self, request, *args, **kwargs):
        _require(request, VIEW_INTAKE_PERMISSION)
        return super().dispatch(request, *args, **kwargs)

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        to_review = FormIntake.to_review().select_related("page")
        context["total"] = to_review.count()
        context["intakes"] = to_review.order_by("received_at")[:LISTED_INTAKES]
        context["can_review"] = self.request.user.has_perm(REVIEW_INTAKE_PERMISSION)
        return context


@require_POST
def mark_reviewed(request, submission_id):
    _require(request, REVIEW_INTAKE_PERMISSION)
    intake = get_object_or_404(FormIntake.to_review(), submission_id=submission_id)
    intake.mark_reviewed(request.user)
    messages.success(request, "The submission is marked as reviewed.")
    return redirect("headless_form_review")


class LastDeploymentPanel(Component):
    name = "last_deployment"
    template_name = "headless/admin/last_deployment_panel.html"
    order = 90

    def get_context_data(self, parent_context):
        context = super().get_context_data(parent_context)
        context["deployment"] = Deployment.objects.select_related("requested_by").first()
        context["tracking_problem"] = build_tracking_problem()
        context["skipped_redirects"] = len(skipped_redirects())
        return context


class WebsiteAlertsPanel(Component):
    """Problems every editor should see at the top of the dashboard."""

    name = "website_alerts"
    template_name = "headless/admin/website_alerts_panel.html"
    order = 10

    def __init__(self, user):
        self.user = user

    def get_context_data(self, parent_context):
        context = super().get_context_data(parent_context)
        context["failed_deployment"] = latest_failed_deployment()
        # Usually fixed by correcting the page named, so every editor sees it.
        context["serialization_failures"] = serialization_failures()
        context["can_view_deployments"] = self.user.has_perm(VIEW_PERMISSION)
        # Leads would silently stop arriving, so every editor sees these.
        context["unusable_addresses"] = forms_with_unusable_addresses()
        context["intakes_to_review"] = (
            FormIntake.to_review().count() if self.user.has_perm(VIEW_INTAKE_PERMISSION) else 0
        )
        return context
