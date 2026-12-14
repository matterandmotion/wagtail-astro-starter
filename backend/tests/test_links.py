"""Links and addresses: what the admin accepts is what the frontend's schemas accept."""

import pytest
from django.core.exceptions import ValidationError

from core.links import normalise_link_url, percent_encode
from core.validators import (
    validate_deliverable_email,
    validate_https_url,
    validate_link_url,
    validate_web_url,
)
from headless.serializers.links import external_href, link_obj
from headless.serializers.pages import notification_recipients, person_obj
from pages.models import Person
from site_settings.blocks import SocialLinkBlock


@pytest.mark.parametrize(
    ("value", "normalised"),
    [
        ("tel:+44 20 7946 0958", "tel:+442079460958"),
        ("tel:+44\u00a020 7946\t0958", "tel:+442079460958"),
        ("mailto:a@b.com?subject=Hi there", "mailto:a@b.com?subject=Hi%20there"),
        ("mailto:info@bücher.de", "mailto:info@xn--bcher-kva.de"),
        ("mailto:a@example.com, b@example.com", "mailto:a@example.com,b@example.com"),
        ("https://example.com/a page/?q=a b#c d", "https://example.com/a%20page/?q=a%20b#c%20d"),
        ("https://bücher.de/straße", "https://xn--bcher-kva.de/stra%C3%9Fe"),
        # UTS #46 as browsers apply it: sharp s and final sigma are kept, not mapped.
        ("https://faß.de/", "https://xn--fa-hia.de/"),
        ("https://ς.example/", "https://xn--3xa.example/"),
        ("mailto:info@faß.de", "mailto:info@xn--fa-hia.de"),
        # In a mailto: URI the local part is percent-encoded (RFC 6068).
        ("mailto:{ops}@example.com", "mailto:%7Bops%7D@example.com"),
        ("https://example.com:65535/", "https://example.com:65535/"),
        ("https://example.com:8443/%20already", "https://example.com:8443/%20already"),
        ("http://[2001:db8::1]:8080/", "http://[2001:db8::1]:8080/"),
        ("  https://example.com/  ", "https://example.com/"),
    ],
)
def test_normalised_links(value, normalised):
    assert normalise_link_url(value) == normalised


def test_percent_encoding_keeps_reserved_characters_and_escapes():
    assert percent_encode("/a b/ü?x=%41&y=<1>") == "/a%20b/%C3%BC?x=%41&y=%3C1%3E"


@pytest.mark.parametrize(
    "value",
    [
        "tel:+44 20 7946 0958",
        "tel:(020) 7946-0958",
        "mailto:a@b.com?subject=Hi there",
        "mailto:info@bücher.de",
        "mailto:a!b@example.com",
        "https://example.com/a page/",
        "https://bücher.de/",
        "http://example.org/",
    ],
)
def test_links_the_admin_accepts(value):
    validate_link_url(value)


@pytest.mark.parametrize(
    "value",
    [
        "tel:",
        "tel:call us",
        "tel:+44 20 7946 0958 ext. 2",
        "mailto:",
        "mailto:?subject=Hi",
        "mailto:not an address",
        "mailto:user@[192.0.2.1]",
        "https://exa mple.com/",
        "https://exa_mple.com/",
        # Django accepts five-digit ports; browsers stop at 65535.
        "https://example.com:65536/",
        "https://example.com:99999/",
        # No IDNA2008 form (a joiner where it is not allowed).
        "https://a\u200db.example/",
        "ftp://example.com/",
        "https://",
        "javascript:alert(1)",
        "/relative/",
    ],
)
def test_links_the_admin_rejects(value):
    with pytest.raises(ValidationError):
        validate_link_url(value)


@pytest.mark.parametrize(
    ("address", "valid"),
    [
        ("info@bücher.de", True),
        ("a!b@example.com", True),
        ("user@localhost", True),
        ("user@[127.0.0.1]", False),
        ("{ops}@example.com", True),
        ("info@faß.de", True),
    ],
)
def test_deliverable_email(address, valid):
    if valid:
        validate_deliverable_email(address)
    else:
        with pytest.raises(ValidationError):
            validate_deliverable_email(address)


class TestSerializedLinks:
    def test_external_links_are_normalised(self):
        link = link_obj({"url": "tel:+44 20 7946 0958", "label": "Call"})
        assert link == {"label": "Call", "href": "tel:+442079460958", "external": True}

    def test_legacy_links_the_website_cannot_use_are_left_out(self, caplog):
        # Stored before validation existed: never reaches a build that would fail.
        assert link_obj({"url": "ftp://example.com/file", "label": "File"}) is None
        assert external_href("https://exa mple.com/") is None
        assert "Leaving out a link" in caplog.text

    def test_social_links_must_be_web_pages(self):
        assert external_href("mailto:a@example.com", web_only=True) is None
        assert external_href("https://example.com/me", web_only=True) == "https://example.com/me"
        SocialLinkBlock().clean({"platform": "x", "url": "http://example.com/me"})
        with pytest.raises(ValidationError):
            SocialLinkBlock().clean({"platform": "x", "url": "ftp://example.com/"})

    def test_notification_recipients_have_ascii_domains(self, caplog):
        recipients = notification_recipients("info@bücher.de, , user@[127.0.0.1]")
        assert recipients == ["info@xn--bcher-kva.de"]
        assert "Leaving out a notification address" in caplog.text

    def test_notification_recipients_keep_their_mailbox(self):
        # Not fass.de (another domain), and the local part is not percent-encoded.
        recipients = notification_recipients("{ops}@faß.de, Info@Example.com")
        assert recipients == ["{ops}@xn--fa-hia.de", "Info@Example.com"]

    @pytest.mark.parametrize(
        ("value", "valid"),
        [
            ("https://example.com:65535/me", True),
            ("https://faß.example/me", True),
            ("https://example.com:65536/me", False),
            ("https://a\u200db.example/me", False),
        ],
    )
    def test_web_addresses_follow_browser_rules(self, value, valid):
        if valid:
            validate_https_url(value)
            validate_web_url(value)
        else:
            with pytest.raises(ValidationError):
                validate_https_url(value)
            with pytest.raises(ValidationError):
                validate_web_url(value)

    def test_person_links_are_normalised(self):
        person = Person(name="Nadia", url="https://faß.example:8443/me")
        assert person_obj(person)["url"] == "https://xn--fa-hia.example:8443/me"
