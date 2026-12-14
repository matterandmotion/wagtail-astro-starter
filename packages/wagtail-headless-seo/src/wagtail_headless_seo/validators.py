"""Validators for settings and page fields.

Values are validated where editors enter them, so serializers can trust what is
stored and never need to guess at free text.
"""

import re
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.utils.translation import gettext_lazy as _

TEMPLATE_PLACEHOLDERS = ("page_title", "site_name")

# ISO 3166-1 alpha-2, all officially assigned codes.
COUNTRY_CODES = frozenset(
    """
    AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM
    BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX
    CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG
    GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR
    IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV
    LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE
    NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO
    RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF
    TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF
    WS YE YT ZA ZM ZW
    """.split()  # noqa: SIM905 (one line per row reads better than 249 items)
)

_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")
_E164_RE = re.compile(r"^\+[1-9][0-9]{6,14}$")
_PHONE_SEPARATORS_RE = re.compile(r"[\s().-]")
_TWITTER_HANDLE_RE = re.compile(r"^@?[A-Za-z0-9_]{1,15}$")
_VERIFICATION_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def validate_title_template(value, *, require_page_title=True):
    """Allow only ``{page_title}`` and ``{site_name}`` placeholders."""
    names = _PLACEHOLDER_RE.findall(value)
    rest = _PLACEHOLDER_RE.sub("", value)
    if (
        any(name not in TEMPLATE_PLACEHOLDERS for name in names)
        or "{" in rest
        or "}" in rest
    ):
        raise ValidationError(
            _("Use only the placeholders {page_title} and {site_name}."),
            code="invalid_placeholder",
        )
    if require_page_title and "{page_title}" not in value:
        raise ValidationError(
            _("The template must contain {page_title}."), code="missing_page_title"
        )


def validate_home_title_template(value):
    validate_title_template(value, require_page_title=False)


def render_title_template(template, *, page_title, site_name):
    """Fill a validated template in one pass, so titles containing braces stay as-is."""
    values = {"page_title": page_title, "site_name": site_name}
    return _PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def normalize_production_url(value):
    return value.strip().rstrip("/").lower() if value else value


def _port_ok(parts):
    """Whether browsers accept the port.

    Django's URLValidator accepts five-digit ports up to 99999; browsers (and
    urlsplit, which raises) stop at 65535.
    """
    try:
        parts.port  # noqa: B018 (reading it raises ValueError for a bad port)
    except ValueError:
        return False
    return True


def validate_production_url(value):
    """An https origin: scheme and host (and port), no path, query or fragment."""
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or not _port_ok(parts)
        or parts.username
        or parts.password
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise ValidationError(
            _("Enter an https origin without a path, such as https://www.example.com."),
            code="invalid_origin",
        )


def validate_canonical_url(value):
    """A site path starting with ``/`` or an absolute http(s) URL."""
    if value.startswith("/") and not value.startswith("//"):
        if any(char.isspace() for char in value):
            raise ValidationError(_("A path cannot contain spaces."), code="invalid")
        return
    validator = URLValidator(schemes=["https", "http"])
    validator(value)
    if not _port_ok(urlsplit(value)):
        raise ValidationError(validator.message, code=validator.code)


def normalize_telephone(value):
    return _PHONE_SEPARATORS_RE.sub("", value) if value else value


def validate_telephone(value):
    if not _E164_RE.match(value):
        raise ValidationError(
            _(
                "Enter the number in international format with the country code, "
                "such as +12025550123."
            ),
            code="invalid_phone",
        )


def validate_country_code(value):
    if value not in COUNTRY_CODES:
        raise ValidationError(
            _("Enter a two-letter ISO 3166-1 country code, such as BD or DE."),
            code="invalid_country",
        )


def normalize_twitter_handle(value):
    value = value.strip()
    if value and not value.startswith("@"):
        value = "@" + value
    return value


def validate_twitter_handle(value):
    if not _TWITTER_HANDLE_RE.match(value):
        raise ValidationError(
            _("Enter an X (Twitter) username such as @example."), code="invalid_handle"
        )


def validate_verification_token(value):
    if not _VERIFICATION_TOKEN_RE.match(value):
        raise ValidationError(
            _(
                "Paste only the code from the content attribute, not the whole "
                "meta tag."
            ),
            code="invalid_token",
        )


def lines(value):
    """Non-empty, stripped lines of a multi-line text field."""
    return [line.strip() for line in (value or "").splitlines() if line.strip()]


def validate_disallow_paths(value):
    for path in lines(value):
        if not path.startswith("/") or any(char.isspace() for char in path):
            raise ValidationError(
                _("“%(path)s” is not a path. Each line must start with /."),
                code="invalid_path",
                params={"path": path},
            )


def validate_profile_urls(value):
    validate = URLValidator(schemes=["https", "http"])
    for url in lines(value):
        try:
            validate(url)
        except ValidationError as error:
            raise ValidationError(
                _("“%(url)s” is not a valid URL. Enter one full URL per line."),
                code="invalid_url",
                params={"url": url},
            ) from error
