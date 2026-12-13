import io

import pytest
from django.core.files.images import ImageFile
from PIL import Image as PILImage
from wagtail.images.models import Image
from wagtail.models import Page, Site

from tests.testapp.models import HomePage
from wagtail_headless_seo.models import SiteStatus, SiteStatusSettings

ORIGIN = "https://www.example.com"


@pytest.fixture
def home(db):
    # Replace the welcome page and site that Wagtail's migrations create.
    Site.objects.all().delete()
    Page.objects.filter(depth=2).delete()
    root = Page.objects.get(depth=1)
    home = root.add_child(instance=HomePage(title="Home", slug="home"))
    Site.objects.create(
        hostname="cms.example.com",
        port=443,
        root_page=home,
        is_default_site=True,
        site_name="Example Co",
    )
    return home


@pytest.fixture
def site(home):
    return Site.objects.get(is_default_site=True)


@pytest.fixture
def production(site):
    """The site with a production URL, still in staging."""
    SiteStatusSettings.objects.create(site=site, production_url=ORIGIN)
    return site


@pytest.fixture
def live(site):
    SiteStatusSettings.objects.create(
        site=site, production_url=ORIGIN, status=SiteStatus.LIVE
    )
    return site


@pytest.fixture
def make_image(db):
    def make(title="Photo", *, width=400, height=300, description="", focal=None):
        buffer = io.BytesIO()
        PILImage.new("RGB", (width, height), "white").save(buffer, "PNG")
        image = Image(
            title=title,
            description=description,
            file=ImageFile(buffer, name=f"{title.lower()}.png"),
        )
        if focal:
            x, y, w, h = focal
            image.focal_point_x, image.focal_point_y = x, y
            image.focal_point_width, image.focal_point_height = w, h
        image.save()
        return image

    return make


def add_page(parent, page, *, publish=True):
    parent.add_child(instance=page)
    if publish:
        page.save_revision().publish()
        page.refresh_from_db()
    else:
        page.live = False
        page.save()
    return page
