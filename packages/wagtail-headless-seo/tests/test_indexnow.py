import json
import logging
import urllib.error
from unittest import mock

import pytest

from tests.conftest import ORIGIN
from wagtail_headless_seo import indexnow
from wagtail_headless_seo.models import SiteStatusSettings


class FakeResponse:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


@pytest.fixture
def urlopen():
    with mock.patch("urllib.request.urlopen") as patched:
        patched.return_value = FakeResponse(200)
        yield patched


def sent(urlopen):
    """The (request, payload) pairs passed to urlopen."""
    return [
        (call.args[0], json.loads(call.args[0].data)) for call in urlopen.call_args_list
    ]


def test_staging_site_submits_nothing(production, urlopen):
    result = indexnow.submit([f"{ORIGIN}/about/"], site=production)
    assert result.skipped == "not_live"
    assert not result.ok
    urlopen.assert_not_called()


def test_live_site_posts_the_protocol_payload(live, urlopen):
    key = SiteStatusSettings.objects.get(site=live).indexnow_key
    result = indexnow.submit(["/about/", f"{ORIGIN}/contact/", "/about/"], site=live)

    assert result.ok
    assert result.submitted == 2
    [(request, payload)] = sent(urlopen)
    assert request.full_url == "https://api.indexnow.org/indexnow"
    assert request.get_method() == "POST"
    assert request.get_header("Content-type") == "application/json; charset=utf-8"
    assert payload == {
        "host": "www.example.com",
        "key": key,
        "keyLocation": f"{ORIGIN}/{key}.txt",
        "urlList": [f"{ORIGIN}/about/", f"{ORIGIN}/contact/"],
    }
    assert urlopen.call_args.kwargs["timeout"] == 10


def test_urls_on_other_hosts_are_ignored(live, urlopen):
    result = indexnow.submit(["https://other.example.org/x/"], site=live)
    assert result.skipped == "no_urls"
    assert result.ignored_urls == ("https://other.example.org/x/",)
    urlopen.assert_not_called()


def test_large_submissions_are_batched(live, urlopen):
    urls = [f"/page-{number}/" for number in range(25)]
    result = indexnow.submit(urls, site=live, batch_size=10)
    assert [len(payload["urlList"]) for _, payload in sent(urlopen)] == [10, 10, 5]
    assert result.submitted == 25
    assert indexnow.MAX_URLS_PER_REQUEST == 10_000


def test_http_errors_are_reported_not_raised(live, urlopen, caplog):
    urlopen.side_effect = [
        FakeResponse(202),
        urllib.error.HTTPError(
            "https://api.indexnow.org/indexnow", 422, "Unprocessable", {}, None
        ),
    ]
    with caplog.at_level(logging.WARNING, logger="wagtail_headless_seo.indexnow"):
        result = indexnow.submit(["/a/", "/b/"], site=live, batch_size=1)
    assert [batch.status for batch in result.batches] == [202, 422]
    assert not result.ok
    assert result.submitted == 1
    assert "422" in caplog.text


def test_network_errors_are_reported_not_raised(live, urlopen):
    urlopen.side_effect = urllib.error.URLError("connection refused")
    result = indexnow.submit(["/a/"], site=live)
    [batch] = result.batches
    assert batch.status is None
    assert "connection refused" in batch.error
    assert not result.ok


def test_timeouts_are_reported_not_raised(live, urlopen):
    urlopen.side_effect = TimeoutError("timed out")
    assert not indexnow.submit(["/a/"], site=live).ok


def test_endpoint_and_timeout_are_configurable(live, urlopen, settings):
    settings.WAGTAIL_HEADLESS_SEO = {
        "INDEXNOW_ENDPOINT": "https://www.bing.com/indexnow",
        "INDEXNOW_TIMEOUT": 3,
    }
    indexnow.submit(["/a/"], site=live)
    assert urlopen.call_args.args[0].full_url == "https://www.bing.com/indexnow"
    assert urlopen.call_args.kwargs["timeout"] == 3
