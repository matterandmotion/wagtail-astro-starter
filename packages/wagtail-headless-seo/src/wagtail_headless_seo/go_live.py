"""The go-live checklist.

Host projects add their own checks with a hook that receives the site and returns a
``GoLiveCheck`` (or a list of them, or None to add nothing)::

    from wagtail import hooks
    from wagtail_headless_seo.go_live import GoLiveCheck

    @hooks.register("register_seo_go_live_check")
    def contact_form_has_recipient(site):
        return GoLiveCheck(
            label="The contact form sends email to someone",
            passed=ContactPage.objects.filter(to_address__gt="").exists(),
            required=True,
        )

Required checks block the Go live button; the others are recommendations.
"""

from dataclasses import dataclass

from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from wagtail import hooks

from .models.settings import (
    OrganizationSettings,
    SeoSettings,
    SiteStatusSettings,
    load_settings,
)

HOOK_NAME = "register_seo_go_live_check"


@dataclass(frozen=True)
class GoLiveCheck:
    label: str
    passed: bool
    required: bool = False
    help_text: str = ""
    #: Where to fix it, such as a settings page.
    fix_url: str = ""


def settings_url(model, site):
    return reverse(
        "wagtailsettings:edit",
        args=[model._meta.app_label, model._meta.model_name, site.pk],
    )


def builtin_checks(site):
    status = load_settings(SiteStatusSettings, site)
    seo = load_settings(SeoSettings, site)
    organization = load_settings(OrganizationSettings, site)
    return [
        GoLiveCheck(
            label=_("Production URL is set"),
            passed=bool(status.production_url),
            required=True,
            help_text=_("Canonical URLs, structured data and the sitemap use it."),
            fix_url=settings_url(SiteStatusSettings, site),
        ),
        GoLiveCheck(
            label=_("Organization name is set"),
            passed=bool(organization.name),
            help_text=_(
                "Search engines and AI assistants show it as who runs the site."
            ),
            fix_url=settings_url(OrganizationSettings, site),
        ),
        GoLiveCheck(
            label=_("Default description is set"),
            passed=bool(seo.default_description.strip()),
            help_text=_("Pages without a meta description of their own use it."),
            fix_url=settings_url(SeoSettings, site),
        ),
        GoLiveCheck(
            label=_("Default share image is set"),
            passed=seo.default_share_image_id is not None,
            help_text=_("Shown when a page without its own image is shared."),
            fix_url=settings_url(SeoSettings, site),
        ),
    ]


def get_go_live_checks(site):
    checks = builtin_checks(site)
    for hook in hooks.get_hooks(HOOK_NAME):
        result = hook(site)
        if isinstance(result, GoLiveCheck):
            checks.append(result)
        elif result:
            checks.extend(result)
    return checks


def can_go_live(checks):
    return all(check.passed for check in checks if check.required)
