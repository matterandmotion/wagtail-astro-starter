import re

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email

from .links import WEB_SCHEMES, normalise_email, normalise_link_url, normalise_web_url

# The frontend owns these top-level paths (API routes, media, Cloudflare
# internals, error pages), so no page may claim them. Every slug starting with
# "_" is reserved too: Astro's /_astro/ assets and Cloudflare's _headers and
# _redirects files live at the root of the static assets.
RESERVED_TOP_LEVEL_SLUGS = frozenset({"api", "media", "cdn-cgi", "404", "500"})
RESERVED_SLUG_PREFIX = "_"

LINK_SCHEMES = (*WEB_SCHEMES, "mailto:", "tel:")

# The address forms the frontend accepts (`z.regexes.html5Email`, what browsers
# accept in <input type="email">): Django also accepts domain literals such as
# user@[192.0.2.1], which no browser or mail service takes.
HTML5_EMAIL = re.compile(
    r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*$"
)
# Digits and the usual visual separators; a leading + for international numbers.
_PHONE_NUMBER = re.compile(r"^\+?[0-9().\-]*[0-9][0-9().\-]*$")

_https_url = URLValidator(schemes=["https"], message="Enter a full address starting with https://.")
_web_url = URLValidator(
    schemes=["http", "https"], message="Enter a full address starting with https:// or http://."
)


def _validate_browser_url(value: str, validator: URLValidator) -> None:
    """Django's URL check, plus what browsers and the frontend's `new URL()` also require.

    Django accepts ports up to 99999 and converts international host names
    with IDNA2003; browsers stop at 65535 and use UTS #46 (`core.links`).
    """
    validator(value)
    try:
        normalise_web_url(value)
    except ValueError as error:
        raise ValidationError(validator.message, code=validator.code) from error


# For addresses that must be web pages, such as a person's profile or a social profile.
def validate_https_url(value: str) -> None:
    _validate_browser_url(value, _https_url)


def validate_web_url(value: str) -> None:
    _validate_browser_url(value, _web_url)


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


def validate_deliverable_email(value: str) -> None:
    """Reject the addresses Django accepts but the frontend and mail services do not.

    Run after Django's `validate_email`. International domains are fine (they
    are sent in their ASCII form); domain literals are not.
    """
    try:
        normalised = normalise_email(value)
    except ValueError:
        normalised = ""
    if not HTML5_EMAIL.match(normalised):
        raise ValidationError(
            "Enter an email address of the form name@example.com.", code="invalid_email"
        )


def _validate_mailto(value: str) -> None:
    addresses = [address for address in value.partition("?")[0].split(",") if address.strip()]
    if not addresses:
        raise ValidationError("Enter an email address after mailto:.", code="invalid_link")
    for address in addresses:
        try:
            validate_email(address.strip())
            validate_deliverable_email(address.strip())
        except ValidationError as error:
            raise ValidationError(
                "Enter a valid email address after mailto:.", code="invalid_link"
            ) from error


def validate_link_url(value: str) -> None:
    """Accept only the absolute links the frontend renders: http(s), mailto and tel.

    Values are checked in their normalised form (`core.links`), which is what
    the serializers emit: a phone number may contain spaces, a URL a space or
    an international domain name.
    """
    value = value.strip()
    if not value.startswith(LINK_SCHEMES) or value in LINK_SCHEMES:
        raise ValidationError(
            "Enter a full address starting with https://, http://, mailto: or tel:.",
            code="invalid_link",
        )
    if value.startswith("tel:"):
        if not _PHONE_NUMBER.match(normalise_link_url(value)[4:]):
            raise ValidationError(
                "Enter a phone number after tel: using digits, spaces, +, -, ( and ) only.",
                code="invalid_link",
            )
    elif value.startswith("mailto:"):
        _validate_mailto(value[7:])
    else:
        try:
            validate_web_url(normalise_link_url(value))
        except (ValidationError, ValueError) as error:
            raise ValidationError("Enter a valid web address.", code="invalid_link") from error
