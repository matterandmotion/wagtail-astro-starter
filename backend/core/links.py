"""Normalised forms of the links and addresses editors type, as the frontend accepts them.

The frontend's schemas accept no whitespace in a link and only plain ASCII
email domains. Editors type `tel:+44 20 7946 0958`, `mailto:a@b.com?subject=Hi
there` or an address on an international domain, all of which have one
unambiguous normalised form. The validators (`core.validators`) check that a
value normalises to something valid, and the serializers emit the normalised
form, so rows stored before a rule existed are normalised too.
"""

import re
from urllib.parse import urlsplit, urlunsplit

import idna

WEB_SCHEMES = ("https://", "http://")
# The highest port browsers accept (`new URL()` rejects more; Django's URLValidator does not).
MAX_PORT = 65535

# What browsers percent-encode in a URL (WHATWG URL Standard: C0 controls,
# space, `"`, `<`, `>`, backtick, braces), plus DEL and every non-ASCII
# character. Existing escapes and reserved characters are left alone.
_ENCODED = re.compile('[\x00-\x20"<>`{}\x7f-\U0010ffff]')
_WHITESPACE = re.compile(r"\s+")


def percent_encode(text: str) -> str:
    """Percent-encode, as UTF-8, the characters a browser would encode in a URL."""
    return _ENCODED.sub(lambda match: "".join(f"%{byte:02X}" for byte in match[0].encode()), text)


def ascii_domain(domain: str) -> str:
    """The domain in its ASCII form, as browsers convert it; raises ValueError when it has none.

    Browsers follow UTS #46 without the transitional mapping (IDNA2008), so
    `faß.de` becomes `xn--fa-hia.de`. Python's own "idna" codec is IDNA2003,
    which would turn it into `fass.de`, a different domain.
    """
    if domain.isascii():
        return domain
    try:
        return idna.encode(domain, uts46=True, transitional=False).decode("ascii")
    except UnicodeError as error:  # idna.IDNAError is a UnicodeError
        raise ValueError(f"{domain!r} is not a valid domain name") from error


def normalise_email(address: str) -> str:
    """An email address with its domain in ASCII form (`info@xn--bcher-kva.de`).

    The local part is the mailbox name and stays as typed; it is
    percent-encoded only inside a `mailto:` link (`normalise_link_url`).
    """
    local, at, domain = address.strip().rpartition("@")
    if not at:
        return address.strip()
    return f"{local}@{ascii_domain(domain)}"


def _ascii_netloc(netloc: str) -> str:
    userinfo, at, hostport = netloc.rpartition("@")
    host, colon, port = hostport, "", ""
    # An IPv6 literal ([2001:db8::1]) has colons of its own.
    if hostport.rfind(":") > hostport.rfind("]"):
        host, colon, port = hostport.rpartition(":")
    if port and not (port.isascii() and port.isdigit() and int(port) <= MAX_PORT):
        raise ValueError(f"{port!r} is not a valid port")
    return f"{userinfo}{at}{ascii_domain(host)}{colon}{port}"


def normalise_web_url(url: str) -> str:
    """An http(s) URL with an ASCII host and its path, query and fragment percent-encoded.

    Raises ValueError for a host with no ASCII form or a port browsers reject.
    """
    parts = urlsplit(url.strip())
    return urlunsplit(
        (
            parts.scheme,
            _ascii_netloc(parts.netloc),
            percent_encode(parts.path),
            percent_encode(parts.query),
            percent_encode(parts.fragment),
        )
    )


def normalise_link_url(value: str) -> str:
    """The normalised form of an absolute link (http, https, mailto or tel).

    Phone numbers lose their spaces, email domains become ASCII, and anything
    else a browser would percent-encode is percent-encoded. Raises ValueError
    for a domain that has no ASCII form or a port out of range. Other values
    are returned stripped.
    """
    value = value.strip()
    if value.startswith("tel:"):
        return "tel:" + _WHITESPACE.sub("", value[4:])
    if value.startswith("mailto:"):
        addresses, question_mark, query = value[7:].partition("?")
        recipients = ",".join(
            percent_encode(normalise_email(address))
            for address in addresses.split(",")
            if address.strip()
        )
        return f"mailto:{recipients}{question_mark}{percent_encode(query)}"
    if value.startswith(WEB_SCHEMES):
        return normalise_web_url(value)
    return value
