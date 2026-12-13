from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

# The frontend owns these top-level paths (API routes, media, Cloudflare
# internals, error pages), so no page may claim them. Every slug starting with
# "_" is reserved too: Astro's /_astro/ assets and Cloudflare's _headers and
# _redirects files live at the root of the static assets.
RESERVED_TOP_LEVEL_SLUGS = frozenset({"api", "media", "cdn-cgi", "404", "500"})
RESERVED_SLUG_PREFIX = "_"

ALLOWED_LINK_SCHEMES = ("https://", "mailto:", "tel:")


def is_reserved_top_level_slug(slug: str) -> bool:
    return slug in RESERVED_TOP_LEVEL_SLUGS or slug.startswith(RESERVED_SLUG_PREFIX)


def validate_child_slug(slug: str, parent) -> None:
    """Reject reserved slugs for pages placed directly under a site's home page."""
    if parent is None or not is_reserved_top_level_slug(slug):
        return
    if parent.is_site_root():
        raise ValidationError(
            {
                "slug": ValidationError(
                    "The address '/%(slug)s/' is reserved for the website itself. "
                    "Please choose another slug.",
                    code="reserved_slug",
                    params={"slug": slug},
                )
            }
        )


def validate_link_url(value: str) -> None:
    """Accept only the absolute link types the frontend renders: https, mailto and tel."""
    if not value.startswith(ALLOWED_LINK_SCHEMES) or value in ALLOWED_LINK_SCHEMES:
        raise ValidationError(
            "Enter a full address starting with https://, mailto: or tel:.",
            code="invalid_link",
        )


# For addresses that must be web pages, such as a person's profile.
validate_https_url = URLValidator(
    schemes=["https"], message="Enter a full address starting with https://."
)
