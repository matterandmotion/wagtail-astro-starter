from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView
from wagtail.admin.ui.components import Component
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin

from .builds import request_full_rebuild, schedule_build
from .models import Deployment

VIEW_PERMISSION = "headless.view_deployment"
TRIGGER_PERMISSION = "headless.trigger_deployment"
RECENT_DEPLOYMENTS = 50


class DeploymentsView(WagtailAdminTemplateMixin, TemplateView):
    template_name = "headless/admin/deployments.html"
    page_title = "Deployments"
    header_icon = "upload"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.has_perm(VIEW_PERMISSION):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["deployments"] = Deployment.objects.select_related("requested_by")[
            :RECENT_DEPLOYMENTS
        ]
        context["can_trigger"] = self.request.user.has_perm(TRIGGER_PERMISSION)
        return context


def _require_trigger_permission(request):
    if not request.user.has_perm(TRIGGER_PERMISSION):
        raise PermissionDenied


@require_POST
def rebuild_now(request):
    _require_trigger_permission(request)
    schedule_build(reason="Rebuild requested in the admin", user=request.user, immediate=True)
    messages.success(request, "A rebuild of the website has been requested.")
    return redirect("headless_deployments")


@require_POST
def full_rebuild(request):
    _require_trigger_permission(request)
    request_full_rebuild(user=request.user)
    messages.success(request, "A full rebuild of the website has been requested.")
    return redirect("headless_deployments")


class LastDeploymentPanel(Component):
    name = "last_deployment"
    template_name = "headless/admin/last_deployment_panel.html"
    order = 90

    def get_context_data(self, parent_context):
        context = super().get_context_data(parent_context)
        context["deployment"] = Deployment.objects.select_related("requested_by").first()
        return context
