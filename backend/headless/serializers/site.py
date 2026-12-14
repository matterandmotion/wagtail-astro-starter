from headless.hashing import set_hash
from headless.seo import site_identity, site_seo
from site_settings.models import FooterSettings, ImageSettings, NavigationSettings, TrackingSettings

from . import SCHEMA_VERSION
from .links import external_href, link_obj, page_link_obj
from .richtext import richtext_segments


def _nav_item(value, children=()) -> dict | None:
    link = link_obj(value)
    if link is None:
        return None
    child_items = [item for child in children if (item := _nav_item(child)) is not None]
    return {**link, "children": child_items}


def _navigation(navigation: NavigationSettings) -> dict:
    primary = [_nav_item(block.value, block.value["children"]) for block in navigation.primary]
    footer = [_nav_item(block.value) for block in navigation.footer]
    # Items pointing at pages that are not live are left out, children included.
    return {
        "primary": [item for item in primary if item is not None],
        "footer": [item for item in footer if item is not None],
    }


def _tracking(tracking: TrackingSettings) -> dict:
    return {
        "ga4": tracking.ga4_measurement_id or None,
        "gtm": tracking.gtm_container_id or None,
        "meta_pixel": tracking.meta_pixel_id or None,
        "consent": {
            "enabled": tracking.consent_enabled,
            "message": tracking.consent_message,
            "accept_label": tracking.consent_accept_label,
            "reject_label": tracking.consent_reject_label,
            "policy": page_link_obj(tracking.consent_policy_page),
        },
    }


def serialize_globals() -> dict:
    footer = FooterSettings.load()
    payload = {
        "schema_version": SCHEMA_VERSION,
        "hash": "",
        "site": site_identity(),
        "seo": site_seo(),
        "tracking": _tracking(TrackingSettings.load()),
        "images": {"quality": ImageSettings.load().quality},
        "navigation": _navigation(NavigationSettings.load()),
        "footer": {
            "text": richtext_segments(footer.text),
            "social": [
                {"platform": block.value["platform"], "url": url}
                for block in footer.social
                if (url := external_href(block.value["url"], web_only=True))
            ],
        },
    }
    return set_hash(payload)
