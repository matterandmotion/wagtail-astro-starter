from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.generic import TemplateView
from wagtail.admin import messages
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.models import Site

from .go_live import can_go_live, get_go_live_checks, settings_url
from .models.settings import SiteStatus, SiteStatusSettings, load_settings


class GoLiveView(WagtailAdminTemplateMixin, TemplateView):
    """Checklist for one site, with buttons to go live or return to staging.

    Allowed for users who may change the site's ``SiteStatusSettings``.
    """

    template_name = "wagtail_headless_seo/admin/go_live.html"
    page_title = gettext_lazy("Go-live checklist")
    header_icon = "clipboard-list"
    http_method_names = ["get", "post"]

    def dispatch(self, request, *args, **kwargs):
        self.sites = (
            SiteStatusSettings.get_permission_policy().sites_user_has_permission_for(
                request.user, "change"
            )
        )
        if not self.sites.exists():
            raise PermissionDenied
        self.site = self.get_site()
        return super().dispatch(request, *args, **kwargs)

    def get_site(self):
        site_id = self.request.POST.get("site") or self.request.GET.get("site")
        if site_id:
            return get_object_or_404(self.sites, pk=site_id)
        current = Site.find_for_request(self.request)
        if current is not None and self.sites.filter(pk=current.pk).exists():
            return current
        return self.sites.order_by("-is_default_site", "hostname").first()

    def get_page_subtitle(self):
        return str(self.site) if self.sites.count() > 1 else ""

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        checks = get_go_live_checks(self.site)
        status = load_settings(SiteStatusSettings, self.site)
        context.update(
            site=self.site,
            sites=self.sites.order_by("-is_default_site", "hostname"),
            status=status,
            checks=checks,
            can_go_live=can_go_live(checks),
            status_settings_url=settings_url(SiteStatusSettings, self.site),
        )
        return context

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")
        if action not in ("go_live", "return_to_staging"):
            return self._redirect()
        with transaction.atomic():
            status, _created = (
                SiteStatusSettings.objects.select_for_update().get_or_create(
                    site=self.site
                )
            )
            if action == "go_live":
                if not can_go_live(get_go_live_checks(self.site)):
                    messages.error(
                        request, _("Complete the required checks before going live.")
                    )
                    return self._redirect()
                status.status = SiteStatus.LIVE
                message = _("%(site)s is live.")
            else:
                status.status = SiteStatus.STAGING
                message = _("%(site)s is back in staging.")
            try:
                status.full_clean()
            except ValidationError as error:
                messages.error(request, " ".join(error.messages))
                return self._redirect()
            status.save()
        messages.success(request, message % {"site": self.site})
        return self._redirect()

    def _redirect(self):
        return redirect(
            f"{reverse('wagtail_headless_seo:go_live')}?site={self.site.pk}"
        )
