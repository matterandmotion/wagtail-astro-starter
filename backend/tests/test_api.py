import pytest
from django.test import Client
from wagtail_headless_seo.models import SiteStatus, SiteStatusSettings

from headless.hashing import content_hash
from headless.serializers import SERIALIZER_VERSION
from headless.snapshots import full_rebuild_token
from pages.models import StandardPage

from .conftest import PREVIEW_TOKEN, TOKEN, standard_page

pytestmark = pytest.mark.django_db

BASE = "/api/headless/v1/"
READ_ENDPOINTS = ["manifest", "entries?ids=page:3", "globals", "redirects", "preview?x=1"]


class TestAuth:
    @pytest.mark.parametrize("endpoint", READ_ENDPOINTS)
    def test_missing_token_is_rejected(self, home, endpoint):
        response = Client().get(BASE + endpoint)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"
        assert response["Cache-Control"] == "no-store"

    @pytest.mark.parametrize("endpoint", READ_ENDPOINTS)
    def test_wrong_token_is_rejected(self, home, endpoint):
        client = Client(headers={"Authorization": "Bearer not-the-token"})
        assert client.get(BASE + endpoint).status_code == 401

    def test_other_auth_schemes_are_rejected(self, home):
        client = Client(headers={"Authorization": f"Basic {TOKEN}"})
        assert client.get(BASE + "manifest").status_code == 401

    @pytest.mark.parametrize("endpoint", READ_ENDPOINTS)
    def test_everything_is_rejected_when_no_token_is_configured(self, home, settings, endpoint):
        settings.HEADLESS_BUILD_TOKEN = ""
        settings.HEADLESS_PREVIEW_TOKEN = ""
        client = Client(headers={"Authorization": "Bearer "})
        assert client.get(BASE + endpoint).status_code == 401

    @pytest.mark.parametrize(("endpoint", "status"), [("globals", 200), ("preview?x=1", 400)])
    def test_the_preview_token_opens_preview_and_globals(self, home, endpoint, status):
        client = Client(headers={"Authorization": f"Bearer {PREVIEW_TOKEN}"})
        assert client.get(BASE + endpoint).status_code == status

    @pytest.mark.parametrize("endpoint", ["manifest", "entries?ids=page:3", "redirects"])
    def test_the_preview_token_opens_nothing_else(self, home, endpoint):
        client = Client(headers={"Authorization": f"Bearer {PREVIEW_TOKEN}"})
        response = client.get(BASE + endpoint)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"

    @pytest.mark.parametrize("endpoint", ["globals", "preview?x=1"])
    def test_the_build_token_opens_preview_and_globals_too(self, home, api, endpoint):
        assert api.get(BASE + endpoint).status_code != 401

    @pytest.mark.parametrize("header", ["Bearer ", "Bearer", ""])
    def test_an_unset_preview_token_never_authenticates(self, home, settings, header):
        settings.HEADLESS_PREVIEW_TOKEN = ""
        client = Client(headers={"Authorization": header})
        assert client.get(BASE + "globals").status_code == 401

    def test_only_get_is_allowed(self, home, api):
        response = api.post(BASE + "manifest")
        assert response.status_code == 405
        assert response.json()["error"]["code"] == "method_not_allowed"


class TestManifest:
    def test_shape(self, home, api):
        about = standard_page(home, "About")
        response = api.get(BASE + "manifest")

        assert response.status_code == 200
        assert response["Cache-Control"] == "no-store"
        assert response["Content-Type"] == "application/json"
        body = response.json()
        assert body["schema_version"] == 1
        assert body["full_rebuild_token"] == full_rebuild_token() == f"{SERIALIZER_VERSION}:0"
        assert body["generated_at"].endswith("Z")
        assert body["count"] == len(body["entries"]) == 2
        assert body["entries"] == [
            {
                "id": f"page:{home.pk}",
                "hash": body["entries"][0]["hash"],
                "path": "/",
                "type": "pages.HomePage",
            },
            {
                "id": f"page:{about.pk}",
                "hash": body["entries"][1]["hash"],
                "path": "/about/",
                "type": "pages.StandardPage",
            },
        ]
        assert len(body["globals_hash"]) == len(body["redirects_hash"]) == 64

    def test_hashes_match_the_served_documents(self, home, api):
        standard_page(home, "About")
        manifest = api.get(BASE + "manifest").json()
        ids = ",".join(entry["id"] for entry in manifest["entries"])
        items = api.get(BASE + f"entries?ids={ids}").json()["items"]
        globals_payload = api.get(BASE + "globals").json()
        redirects_payload = api.get(BASE + "redirects").json()

        assert [item["hash"] for item in items] == [e["hash"] for e in manifest["entries"]]
        for item in items:
            assert content_hash(item) == item["hash"]
        assert content_hash(globals_payload) == globals_payload["hash"] == manifest["globals_hash"]
        assert content_hash(redirects_payload) == redirects_payload["hash"]
        assert redirects_payload["hash"] == manifest["redirects_hash"]

    def test_drafts_and_unpublished_pages_are_not_listed(self, home, api):
        draft = StandardPage(title="Draft", slug="draft", live=False)
        home.add_child(instance=draft)
        ids = [entry["id"] for entry in api.get(BASE + "manifest").json()["entries"]]
        assert f"page:{draft.pk}" not in ids


class TestEntries:
    def test_returns_items_in_requested_order_and_lists_missing_ids(self, home, api):
        about = standard_page(home, "About")
        api.get(BASE + "manifest")

        response = api.get(BASE + f"entries?ids=page:{about.pk},page:999,page:{home.pk},bogus")

        assert response.status_code == 200
        body = response.json()
        assert body["schema_version"] == 1
        assert [item["id"] for item in body["items"]] == [f"page:{about.pk}", f"page:{home.pk}"]
        assert body["missing"] == ["page:999", "bogus"]

    def test_at_most_100_ids(self, home, api):
        ids = ",".join(f"page:{n}" for n in range(101))
        response = api.get(BASE + f"entries?ids={ids}")
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "too_many_ids"

        ids = ",".join(f"page:{n}" for n in range(100))
        assert api.get(BASE + f"entries?ids={ids}").status_code == 200

    def test_ids_are_required(self, home, api):
        assert api.get(BASE + "entries").status_code == 400
        assert api.get(BASE + "entries?ids=,").status_code == 400


class TestGlobalsAndRedirects:
    def test_globals_shape(self, home, api):
        body = api.get(BASE + "globals").json()
        assert set(body) >= {
            "schema_version",
            "hash",
            "site",
            "seo",
            "tracking",
            "images",
            "navigation",
            "footer",
        }
        assert body["site"] == {
            "name": "My website",
            "status": "staging",
            "production_url": "https://www.example.com",
            "language": "en",
        }
        assert body["seo"]["robots_txt"] == "User-agent: *\nAllow: /\n"
        assert body["seo"]["indexnow_key"] is None
        assert body["tracking"]["consent"]["enabled"] is False
        assert body["images"] == {"quality": 85}

    def test_live_site_advertises_the_sitemap(self, home, api):
        SiteStatusSettings.objects.update(status=SiteStatus.LIVE, indexnow_key="0123456789abcdef")
        body = api.get(BASE + "globals").json()
        assert body["site"]["status"] == "live"
        assert body["seo"]["robots_txt"].endswith(
            "\nSitemap: https://www.example.com/sitemap.xml\n"
        )
        assert body["seo"]["indexnow_key"] == "0123456789abcdef"

    def test_redirects_shape(self, home, api):
        body = api.get(BASE + "redirects").json()
        assert body["schema_version"] == 1
        assert body["items"] == []


class TestPreview:
    def test_returns_the_draft_as_an_entry(self, home, api):
        about = standard_page(home, "About")
        about.title = "About (draft)"
        preview = about.create_page_preview()

        response = api.get(BASE + f"preview?content_type=pages.standardpage&token={preview.token}")

        assert response.status_code == 200
        assert response["Cache-Control"] == "no-store"
        entry = response.json()["entry"]
        assert response.json()["schema_version"] == 1
        assert entry["id"] == f"page:{about.pk}"
        assert entry["title"] == "About (draft)"
        assert entry["path"] == "/about/"

    def test_preview_of_a_page_that_was_never_saved(self, home, api):
        page = StandardPage(title="Brand new", slug="brand-new")
        # What Wagtail's "preview on create" view does before rendering.
        page.depth = home.depth + 1
        page.path = home.path + "0099"
        page.locale = home.locale
        preview = page.create_page_preview()

        response = api.get(BASE + f"preview?content_type=pages.standardpage&token={preview.token}")

        assert response.status_code == 200
        entry = response.json()["entry"]
        assert entry["id"] == "page:0"
        assert entry["path"] == "/brand-new/"
        assert entry["first_published_at"] is None

    def test_bad_token(self, home, api):
        response = api.get(BASE + "preview?content_type=pages.standardpage&token=forged")
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_token"

    def test_unknown_content_type(self, home, api):
        response = api.get(BASE + "preview?content_type=auth.user&token=x")
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_content_type"

    def test_expired_preview(self, home, api):
        about = standard_page(home, "About")
        preview = about.create_page_preview()
        preview.delete()
        response = api.get(BASE + f"preview?content_type=pages.standardpage&token={preview.token}")
        assert response.status_code == 404

    def test_wagtail_preview_redirects_to_the_frontend_preview_route(self, home, rf):
        about = standard_page(home, "About")
        response = about.serve_preview(rf.get("/"), about.default_preview_mode)
        assert response.status_code == 302
        # Frontend URLs end with a slash, so the preview opens without a redirect.
        assert response["Location"].startswith(
            "https://staging.example.com/api/preview/?content_type=pages.standardpage&token="
        )


def test_health_check_needs_no_token(db):
    response = Client().get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
