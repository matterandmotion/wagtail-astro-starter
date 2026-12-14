"""Awkward but valid content, for the edge-case contract fixtures.

Everything here goes through the validation the admin applies (block and
model cleaning, Wagtail's own RedirectForm), so the exported fixtures show
what the backend accepts. The frontend validates them with its zod schemas in
CI (`pnpm contract:check`): if the admin accepts a value the frontend would
reject, that check fails. A few rows stored before a rule existed ("legacy")
skip validation on purpose, to show that the serializers leave them out
instead of emitting them.

Seeded on top of the demo content (pages.demo), only into the throwaway
database the fixtures are exported from.
"""

from django.core.exceptions import ValidationError
from wagtail.contrib.redirects.forms import RedirectForm
from wagtail.contrib.redirects.models import Redirect
from wagtail.models import Page, Site

from site_settings.blocks import SocialLinkBlock
from site_settings.models import FooterSettings, NavigationSettings

from .blocks import BodyBlock, RequiredLinkBlock
from .demo import _at, _block_id
from .models import FormField, FormPage, StandardPage

# Links the admin accepts and normalises: spaces, international domains, http.
EDGE_CASE_LINKS = [
    ("Phone with spaces", "tel:+44 20 7946 0958"),
    ("Email with a subject", "mailto:hello@example.com?subject=Hi there"),
    ("Address with a space", "https://example.com/a page/?q=a b"),
    ("International domain", "https://bücher.example/straße"),
    ("International email", "mailto:info@bücher.example"),
    ("Plain http", "http://legacy.example.org/"),
    # Browsers keep ß and final sigma (xn--fa-hia, xn--3xa), unlike IDNA2003.
    ("Sharp s domain", "https://faß.example/"),
    ("Final sigma domain", "https://ς.example/"),
    ("Email with braces", "mailto:{ops}@faß.example"),
    ("Highest port", "https://example.com:65535/"),
]


def _clean_body(raw: list[dict]) -> list[dict]:
    block = BodyBlock()
    block.clean(block.to_python(raw))
    return raw


def _cta(number: int, label: str, url: str) -> dict:
    return {
        "type": "call_to_action",
        "id": _block_id(number),
        "value": {
            "heading": label,
            "text": "",
            "link": {"page": None, "document": None, "url": url, "label": label},
        },
    }


def _redirect(**data) -> Redirect:
    form = RedirectForm(data={"is_permanent": "on", **data})
    if not form.is_valid():
        raise ValidationError(form.errors.as_text())
    return form.save()


def _add(parent: Page, page: Page) -> Page:
    page.live = False
    # Page.save() and save_revision() run the model validation the admin runs.
    parent.add_child(instance=page)
    page.save_revision().publish()
    return page


def _edge_case_page(home: Page) -> StandardPage:
    page = StandardPage(
        title="Edge cases",
        slug="edge-cases",
        intro="Links in every form the admin accepts.",
        body=_clean_body(
            [_cta(101 + index, label, url) for index, (label, url) in enumerate(EDGE_CASE_LINKS)]
        ),
    )
    # Legacy: an ftp link saved before links were validated. The block is kept;
    # its link is left out.
    page.body = [*page.body.raw_data, _cta(120, "Legacy ftp link", "ftp://files.example.org/")]
    return _add(home, page)


def _form_page(home: Page) -> FormPage:
    page = FormPage(
        title="Edge case form",
        slug="edge-case-form",
        to_address="info@bücher.example, hello@example.com, {ops}@faß.example",
        subject="",
    )
    page.form_fields = [
        FormField(label="Your name", field_type="singleline", required=True),
        FormField(label="E-mail (work)", field_type="email", required=True),
    ]
    for field in page.form_fields.all():
        field.clean()
    return _add(home, page)


def _legacy_form_page(home: Page) -> FormPage:
    # Legacy: published before a form needed a field, and given an address
    # the mailer cannot send to before addresses were checked. The frontend
    # renders the page without a form; the address is left out.
    page = _add(home, FormPage(title="Legacy form", slug="legacy-form", subject="Old form"))
    FormPage.objects.filter(pk=page.pk).update(to_address="ops@[192.0.2.1]")
    return page


def _settings() -> None:
    navigation = NavigationSettings.load()
    link = {"page": None, "document": None, "url": "tel:+44 20 7946 0958", "label": "Call us"}
    RequiredLinkBlock().clean(RequiredLinkBlock().to_python(link))
    navigation.footer = [
        *navigation.footer.raw_data,
        {"type": "link", "id": _block_id(130), "value": link},
    ]
    navigation.save()

    footer = FooterSettings.load()
    profile = {"platform": "x", "url": "http://social.example.org/example"}
    SocialLinkBlock().clean(SocialLinkBlock().to_python(profile))
    # The frontend parses social links with `new URL()`.
    international = {"platform": "instagram", "url": "https://faß.example:65535/example"}
    SocialLinkBlock().clean(SocialLinkBlock().to_python(international))
    footer.social = [
        *footer.social.raw_data,
        {"type": "profile", "id": _block_id(131), "value": profile},
        {"type": "profile", "id": _block_id(133), "value": international},
        # Legacy: URLBlock used to accept ftp addresses. Left out.
        {
            "type": "profile",
            "id": _block_id(132),
            "value": {"platform": "github", "url": "ftp://files.example.org/"},
        },
    ]
    footer.save()


def _redirects(edge_cases: StandardPage) -> None:
    # Wagtail stores the path decoded; the website gets it percent-encoded.
    _redirect(old_path="/old page", redirect_page=edge_cases.pk)
    _redirect(old_path="/über-uns", redirect_link="https://bücher.example/über")
    _redirect(old_path="/partner", redirect_link="http://legacy.example.org/")
    _redirect(old_path="/fass", redirect_link="https://faß.example/")
    # An old file address of the home page: Cloudflare serves the page at / only.
    _redirect(old_path="/index.html", redirect_page=edge_cases.get_parent().pk)
    # Left out, and listed on the Deployments page:
    _redirect(old_path="/edge-cases", redirect_link="https://example.com/")  # a page wins
    _redirect(old_path="/robots.txt", redirect_link="https://example.com/")  # the website's
    _redirect(old_path="/search?q=old", redirect_page=edge_cases.pk)  # query string
    _redirect(old_path="/files", redirect_link="ftp://files.example.org/")  # not a web address


def seed_edge_cases() -> None:
    home = Site.objects.get(is_default_site=True).root_page
    edge_cases = _edge_case_page(home)
    form = _form_page(home)
    legacy_form = _legacy_form_page(home)
    for page, day in ((edge_cases, 11), (form, 12), (legacy_form, 13)):
        Page.objects.filter(pk=page.pk).update(
            first_published_at=_at(day), last_published_at=_at(day)
        )
    _settings()
    _redirects(edge_cases)
