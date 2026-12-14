"""Deterministic demo content for local development and the contract fixtures.

Running it twice leaves existing objects alone; on an empty database it
always produces the same ids, dates, file names and block ids, so the
exported fixtures are byte-for-byte reproducible.
"""

import datetime
import io

from django.core.files.base import ContentFile
from django.core.files.images import ImageFile
from PIL import Image as PILImage
from PIL import ImageDraw
from wagtail.contrib.redirects.models import Redirect
from wagtail.documents import get_document_model
from wagtail.images import get_image_model
from wagtail.models import Page, Site
from wagtail_headless_seo.models import (
    CrawlerSettings,
    OrganizationSettings,
    SeoSettings,
    SiteStatusSettings,
)

from site_settings.models import FooterSettings, NavigationSettings

from .models import (
    ArticleIndexPage,
    ArticlePage,
    FormField,
    FormPage,
    HomePage,
    Person,
    StandardPage,
)

SITE_NAME = "Example Co"
PRODUCTION_URL = "https://www.example.com"


def _at(day: int, hour: int = 9, minute: int = 0) -> datetime.datetime:
    return datetime.datetime(2026, 12, day, hour, minute, tzinfo=datetime.UTC)


def _block_id(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


def _jpeg(width: int, height: int, colour: tuple[int, int, int]) -> bytes:
    canvas = PILImage.new("RGB", (width, height), colour)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([width // 4, height // 4, width * 3 // 4, height * 3 // 4], fill=(240, 240, 235))
    buffer = io.BytesIO()
    canvas.save(buffer, format="JPEG", quality=80)
    return buffer.getvalue()


def _image(title, filename, size, colour, description="", focal_area=None):
    image_model = get_image_model()
    image = image_model.objects.filter(title=title).first()
    if image is None:
        image = image_model(
            title=title,
            description=description,
            file=ImageFile(io.BytesIO(_jpeg(*size, colour)), name=filename),
        )
        if focal_area:
            x, y, width, height = focal_area
            image.focal_point_x, image.focal_point_y = x, y
            image.focal_point_width, image.focal_point_height = width, height
        image.save()
    return image


def _document():
    document_model = get_document_model()
    document = document_model.objects.filter(title="Studio brochure").first()
    if document is None:
        document = document_model(
            title="Studio brochure",
            file=ContentFile(b"%PDF-1.4\n%demo brochure\n", name="brochure.pdf"),
        )
        document.save()
    return document


def _child(parent: Page, slug: str, build) -> Page:
    """Return the existing child page with `slug`, or create and publish it."""
    existing = parent.get_children().filter(slug=slug).specific().first()
    if existing is not None:
        return existing
    page = build()
    page.slug = slug
    page.live = False
    parent.add_child(instance=page)
    page.save_revision().publish()
    return page


def _publish(page: Page) -> None:
    page.save_revision().publish()


def _richtext_about(contact: Page, document, image) -> str:
    return (
        "<p>We are a small team of architects and interior designers. "
        f'If you have a project in mind, <a linktype="page" id="{contact.pk}">get in touch</a> '
        f'or download our <a linktype="document" id="{document.pk}">studio brochure</a>.</p>'
        f'<embed embedtype="image" id="{image.pk}" format="right" alt="Sketches pinned to a wall"/>'
        "<h2>What we do</h2>"
        "<ul><li>Homes and apartments</li><li>Workplaces</li><li>Retail interiors</li></ul>"
    )


def _seo_settings(site: Site, share_image) -> None:
    """Search & social, Organization, AI & crawlers and Site status (still staging)."""
    seo = SeoSettings.for_site(site)
    if not seo.default_description:
        seo.home_title_template = "{site_name}: architecture and interiors"
        seo.default_description = (
            "Example Co designs homes, workplaces and shops: architecture and interiors "
            "built to last."
        )
        seo.default_share_image = share_image
        seo.save()

    organization = OrganizationSettings.for_site(site)
    if not organization.name:
        organization.schema_type = "ProfessionalService"
        organization.name = SITE_NAME
        organization.description = "An architecture and interior design studio."
        organization.email = "hello@example.com"
        organization.telephone = "+12025550123"
        organization.street_address = "1 Example Plaza NW"
        organization.address_locality = "Washington"
        organization.address_region = "DC"
        organization.postal_code = "20001"
        organization.address_country = "US"
        organization.same_as = "https://instagram.com/example"
        organization.save()

    crawlers = CrawlerSettings.for_site(site)
    if not crawlers.llms_summary:
        crawlers.llms_summary = "Example Co is an architecture and interior design studio."
        crawlers.save()

    status = SiteStatusSettings.for_site(site)
    if not status.production_url:
        status.production_url = PRODUCTION_URL
        status.save()


def seed() -> HomePage:
    site = Site.objects.get(is_default_site=True)
    if site.site_name != SITE_NAME:
        site.site_name = SITE_NAME
        site.save()

    studio = _image("Studio", "studio.jpg", (1600, 1000), (176, 160, 140))
    team = _image(
        "Team",
        "team.jpg",
        (1200, 800),
        (120, 135, 150),
        description="The team in the studio",
        focal_area=(504, 280, 240, 160),
    )
    sketch = _image("Sketches", "sketches.jpg", (800, 1000), (200, 190, 170))
    portrait = _image("Portrait", "portrait.jpg", (600, 600), (150, 120, 110))
    share_card = _image(
        "Share card",
        "share-card.jpg",
        (1200, 630),
        (90, 110, 100),
        description="The Example Co studio",
    )
    document = _document()

    person = Person.objects.filter(name="Nadia Rahman").first()
    if person is None:
        person = Person.objects.create(
            name="Nadia Rahman",
            role="Principal",
            image=portrait,
            url="https://www.example.com/people/nadia/",
        )

    home = site.root_page.specific
    if not home.hero_heading:
        home.hero_heading = "We design spaces"
        home.hero_text = "Architecture and interiors for homes, workplaces and shops."
        home.hero_image = studio
        home.body = [
            {
                "type": "paragraph",
                "id": _block_id(1),
                "value": {"content": "<p>Thoughtful rooms, built to last.</p>"},
            },
        ]
        _publish(home)

    def build_contact():
        page = FormPage(
            title="Contact",
            intro="<p>Tell us about your project and we will reply within two working days.</p>",
            thank_you="<p>Thank you. We will be in touch soon.</p>",
            submit_label="Send",
            to_address="hello@example.com",
            subject="New enquiry from the website",
        )
        page.form_fields = [
            FormField(label="Your name", field_type="singleline", required=True),
            FormField(label="Email", field_type="email", required=True),
            FormField(
                label="Topic", field_type="dropdown", required=False, choices="Projects\nCareers"
            ),
            FormField(label="Message", field_type="multiline", required=True),
        ]
        return page

    contact = _child(home, "contact", build_contact)
    journal = _child(
        home,
        "journal",
        lambda: ArticleIndexPage(title="Journal", intro="<p>News and notes from the studio.</p>"),
    )

    def build_about():
        return StandardPage(
            title="About us",
            intro="Who we are and how we work.",
            search_description="Who we are and how we work.",
            body=[
                {
                    "type": "heading",
                    "id": _block_id(11),
                    "value": {"text": "Our studio", "level": "2"},
                },
                {
                    "type": "paragraph",
                    "id": _block_id(12),
                    "value": {"content": _richtext_about(contact, document, sketch)},
                },
                {
                    "type": "image",
                    "id": _block_id(13),
                    "value": {"image": team.pk, "alt": "", "caption": "Our team in 2026"},
                },
                {
                    "type": "quote",
                    "id": _block_id(14),
                    "value": {"text": "Good rooms make good days.", "attribution": "Nadia Rahman"},
                },
                {
                    "type": "call_to_action",
                    "id": _block_id(15),
                    "value": {
                        "heading": "Read our journal",
                        "text": "Projects, process and studio news.",
                        "link": {"page": journal.pk, "document": None, "url": "", "label": ""},
                    },
                },
                {
                    "type": "gallery",
                    "id": _block_id(16),
                    "value": {
                        "images": [
                            {
                                "type": "item",
                                "id": _block_id(17),
                                "value": {"image": studio.pk, "alt": "", "caption": "The studio"},
                            },
                            {
                                "type": "item",
                                "id": _block_id(18),
                                "value": {
                                    "image": sketch.pk,
                                    "alt": "Pencil sketches of a kitchen",
                                    "caption": "",
                                },
                            },
                        ]
                    },
                },
            ],
        )

    about = _child(home, "about", build_about)

    _child(
        journal,
        "new-studio",
        lambda: ArticlePage(
            title="Opening our new studio",
            date=datetime.date(2026, 11, 30),
            excerpt="We have moved into a light-filled space by the river.",
            image=studio,
            author=person,
            body=[
                {
                    "type": "paragraph",
                    "id": _block_id(21),
                    "value": {"content": "<p>After two years of planning, we have moved.</p>"},
                }
            ],
        ),
    )
    _child(
        journal,
        "natural-light",
        lambda: ArticlePage(
            title="Notes on natural light",
            date=datetime.date(2026, 10, 15),
            excerpt="How we plan rooms around the sun.",
            author=person,
            body=[
                {
                    "type": "quote",
                    "id": _block_id(31),
                    "value": {"text": "Follow the light.", "attribution": ""},
                }
            ],
        ),
    )

    # Fixed publication dates keep the fixtures reproducible.
    dates = {
        home.pk: (_at(1), _at(1)),
        contact.pk: (_at(1), _at(2)),
        journal.pk: (_at(1), _at(3)),
        about.pk: (_at(1), _at(10, 12, 30)),
    }
    for article, published in ArticlePage.objects.child_of(journal).values_list("pk", "date"):
        moment = datetime.datetime.combine(published, datetime.time(9), tzinfo=datetime.UTC)
        dates[article] = (moment, moment)
    for pk, (first, last) in dates.items():
        Page.objects.filter(pk=pk).update(first_published_at=first, last_published_at=last)

    navigation = NavigationSettings.load()
    if not navigation.primary and not navigation.footer:
        navigation.primary = [
            {
                "type": "item",
                "id": _block_id(41),
                "value": {
                    "page": about.pk,
                    "document": None,
                    "url": "",
                    "label": "About",
                    "children": [
                        {
                            "type": "item",
                            "id": _block_id(42),
                            "value": {
                                "page": contact.pk,
                                "document": None,
                                "url": "",
                                "label": "",
                            },
                        }
                    ],
                },
            },
            {
                "type": "item",
                "id": _block_id(43),
                "value": {
                    "page": journal.pk,
                    "document": None,
                    "url": "",
                    "label": "",
                    "children": [],
                },
            },
        ]
        navigation.footer = [
            {
                "type": "link",
                "id": _block_id(44),
                "value": {"page": None, "document": document.pk, "url": "", "label": "Brochure"},
            },
        ]
        navigation.save()

    footer = FooterSettings.load()
    if not footer.text:
        footer.text = "<p>© Example Co</p>"
        footer.social = [
            {
                "type": "profile",
                "id": _block_id(51),
                "value": {"platform": "instagram", "url": "https://instagram.com/example"},
            }
        ]
        footer.save()

    if not Redirect.objects.filter(old_path="/old-about").exists():
        Redirect.objects.create(old_path="/old-about", redirect_page=about, site=site)

    _seo_settings(site, share_card)
    return home
