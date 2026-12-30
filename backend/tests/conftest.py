import io

import pytest
import requests
from django.core.files.images import ImageFile
from django.test import Client
from PIL import Image as PILImage
from wagtail.images import get_image_model
from wagtail.models import Site
from wagtail_headless_seo.models import SiteStatusSettings

from headless import builds
from headless.snapshots import drain
from pages.models import ArticleIndexPage, ArticlePage, StandardPage

TOKEN = "test-build-token"
PREVIEW_TOKEN = "test-preview-token"
PRODUCTION_URL = "https://www.example.com"
HOOK_URL = "https://api.cloudflare.com/client/v4/workers/builds/deploy_hooks/secret-hook-id"
BUILD_UUID = "4f2c5d3e-1b2a-4c3d-9e8f-0a1b2c3d4e5f"


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return settings.MEDIA_ROOT


@pytest.fixture
def home(db):
    """The default site's home page, on a site in staging with its production URL set."""
    site = Site.objects.select_related("root_page").get(is_default_site=True)
    SiteStatusSettings.objects.create(site=site, production_url=PRODUCTION_URL)
    return site.root_page.specific


@pytest.fixture
def api():
    return Client(headers={"Authorization": f"Bearer {TOKEN}"})


def make_image(title="Photo", size=(1200, 800), name=None, **fields):
    buffer = io.BytesIO()
    PILImage.new("RGB", size, (90, 120, 150)).save(buffer, format="JPEG")
    image = get_image_model()(
        title=title,
        file=ImageFile(buffer, name=name or f"{title.lower().replace(' ', '-')}.jpg"),
        **fields,
    )
    image.save()
    return image


def add_page(parent, page, *, publish=True):
    """Create `page` under `parent` the way the admin does, publishing it unless told not to."""
    page.live = False
    parent.add_child(instance=page)
    if publish:
        page.save_revision().publish()
    page.refresh_from_db()
    return page


def standard_page(parent, title, slug=None, **fields):
    return add_page(parent, StandardPage(title=title, slug=slug or title.lower(), **fields))


def article_setup(home):
    index = add_page(home, ArticleIndexPage(title="Journal", slug="journal"))
    article = add_page(
        index,
        ArticlePage(title="First post", slug="first-post", excerpt="Hello", date="2026-11-30"),
    )
    return index, article


def settle():
    """Process every dirty key without scheduling builds; return the keys that changed."""
    return set(drain(schedule_build=False))


@pytest.fixture
def broken_pages(monkeypatch):
    """Make standard pages fail to serialize: add their ids to the returned set."""
    from headless.serializers.pages import StandardPageSerializer

    broken = set()
    original = StandardPageSerializer.data

    def data(self, page):
        if page.pk in broken:
            raise ValueError(f"cannot serialize {page.title}")
        return original(self, page)

    monkeypatch.setattr(StandardPageSerializer, "data", data)
    return broken


class FakeResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body

    def raise_for_status(self):
        if self.status_code >= 400:
            # Like requests, which attaches the response to the error.
            raise requests.HTTPError(f"{self.status_code} error", response=self)

    def json(self):
        if self._body is None:
            raise ValueError("no JSON")
        return self._body


@pytest.fixture
def hook(settings, monkeypatch):
    """Configure the deploy hook; call it with the response the hook should give."""
    settings.CLOUDFLARE_DEPLOY_HOOK_URL = HOOK_URL
    calls = []

    def respond_with(response):
        def fake_post(url, timeout):
            calls.append(url)
            if isinstance(response, Exception):
                raise response
            return response

        monkeypatch.setattr(builds.requests, "post", fake_post)

    respond_with.calls = calls
    return respond_with


@pytest.fixture
def cloudflare_api(settings, monkeypatch):
    """The Workers Builds API: fill `responses[build_uuid]` with what it answers."""
    settings.CLOUDFLARE_ACCOUNT_ID = "account-id"
    settings.CLOUDFLARE_API_TOKEN = "api-token"
    calls = []
    responses = {}

    def fake_get(url, headers, timeout):
        calls.append((url, headers))
        return responses[url.rsplit("/", 1)[-1]]

    monkeypatch.setattr(builds.requests, "get", fake_get)
    return responses, calls
