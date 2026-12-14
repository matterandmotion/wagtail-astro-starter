"""The starter's own checks on the go-live checklist (wagtail-headless-seo).

Registered in wagtail_hooks.py. A missing deploy hook or missing build
tracking blocks going live: without the hook the live site would never be
built, and without tracking nobody would notice its builds failing (and
search engines would never hear of changes through IndexNow).
"""

from urllib.parse import urlsplit

from django.conf import settings
from django.urls import reverse
from wagtail_headless_seo.go_live import GoLiveCheck
from wagtail_headless_seo.models import SiteStatusSettings

from site_settings.models import TrackingSettings

from .builds import builds_are_tracked


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "") if url else ""


def starter_checks(site) -> list[GoLiveCheck]:
    if not site.is_default_site:
        return []  # this backend only builds the default site
    production_url = (
        SiteStatusSettings.objects.filter(site=site)
        .values_list("production_url", flat=True)
        .first()
        or ""
    )
    tracking = TrackingSettings.load()
    return [
        GoLiveCheck(
            label="The website is rebuilt after changes",
            passed=bool(settings.CLOUDFLARE_DEPLOY_HOOK_URL),
            required=True,
            help_text=(
                "Set CLOUDFLARE_DEPLOY_HOOK_URL in the backend's environment. Without "
                "it, going live and later edits never reach the website."
            ),
        ),
        GoLiveCheck(
            label="Build results are tracked",
            passed=builds_are_tracked(),
            required=True,
            help_text=(
                "Set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN (Workers CI Read) in the "
                "backend's environment. Without them Deployments cannot show whether a build "
                "failed, and search engines are never told about changed pages (IndexNow)."
            ),
            fix_url=reverse("headless_deployments"),
        ),
        GoLiveCheck(
            label="Previews open on the production domain",
            passed=bool(production_url) and _host(settings.FRONTEND_URL) == _host(production_url),
            help_text=(
                f"FRONTEND_URL is {settings.FRONTEND_URL}. Previews and media links in "
                "the admin use it: once the production domain serves the website, set "
                "FRONTEND_URL to the production URL and restart the backend."
            ),
        ),
        GoLiveCheck(
            label="Analytics are set up",
            passed=bool(
                tracking.ga4_measurement_id or tracking.gtm_container_id or tracking.meta_pixel_id
            ),
            help_text="Optional. Tracking only ever runs on the live site.",
            fix_url=reverse("wagtailsettings:edit", args=["site_settings", "trackingsettings"]),
        ),
    ]
