"""IndexNow: tell Bing, Yandex, Seznam, Naver and others that URLs changed.

Submissions go to the shared endpoint (api.indexnow.org), which forwards them to
every participating engine. Google does not take part; it reads the sitemap.

The engines verify a submission by fetching ``{production_url}/{key}.txt``, which
the frontend serves while the site is live. Protocol:
https://www.indexnow.org/documentation
"""

import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

from . import __version__
from .conf import get_setting
from .models.settings import SiteStatusSettings, load_settings
from .paths import absolute_url
from .resolve import default_site

logger = logging.getLogger(__name__)

#: The protocol's limit of URLs per POST request.
MAX_URLS_PER_REQUEST = 10_000

#: 200 means submitted; 202 means received while the key is still being verified.
ACCEPTED_STATUSES = frozenset({200, 202})


@dataclass(frozen=True)
class BatchResult:
    urls: int
    status: int | None
    error: str = ""

    @property
    def ok(self):
        return self.status in ACCEPTED_STATUSES


@dataclass(frozen=True)
class SubmitResult:
    """What happened to a submission. ``skipped`` explains why nothing was sent."""

    batches: tuple[BatchResult, ...] = ()
    skipped: str = ""
    ignored_urls: tuple[str, ...] = ()

    @property
    def ok(self):
        return not self.skipped and all(batch.ok for batch in self.batches)

    @property
    def submitted(self):
        return sum(batch.urls for batch in self.batches if batch.ok)


def submit(urls, *, site=None, batch_size=MAX_URLS_PER_REQUEST):
    """Submit changed URLs (absolute, or paths on the production site).

    Only live sites submit. URLs on other hosts are ignored, since the engines
    reject a request that contains any. Never raises on HTTP or network errors:
    a failed notice only means engines find the change on their next visit, so it
    is logged and reported in the result instead.
    """
    site = site or default_site()
    status = load_settings(SiteStatusSettings, site)
    if not status.is_live:
        return SubmitResult(skipped="not_live")
    if not status.indexnow_key or not status.production_url:
        return SubmitResult(skipped="not_configured")

    origin = status.production_url
    host = urlsplit(origin).hostname
    accepted, ignored = [], []
    for url in dict.fromkeys(absolute_url(origin, url) for url in urls if url):
        (accepted if urlsplit(url).hostname == host else ignored).append(url)
    if ignored:
        logger.warning("IndexNow: ignoring %d URL(s) not on %s", len(ignored), host)
    if not accepted:
        return SubmitResult(skipped="no_urls", ignored_urls=tuple(ignored))

    batches = tuple(
        _post(
            {
                "host": host,
                "key": status.indexnow_key,
                "keyLocation": f"{origin}/{status.indexnow_key}.txt",
                "urlList": accepted[start : start + batch_size],
            }
        )
        for start in range(0, len(accepted), batch_size)
    )
    return SubmitResult(batches=batches, ignored_urls=tuple(ignored))


def _post(payload):
    count = len(payload["urlList"])
    request = urllib.request.Request(  # noqa: S310 (the endpoint is an https setting)
        get_setting("INDEXNOW_ENDPOINT"),
        data=json.dumps(payload).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": f"wagtail-headless-seo/{__version__}",
        },
    )
    try:
        with urllib.request.urlopen(  # noqa: S310
            request, timeout=get_setting("INDEXNOW_TIMEOUT")
        ) as response:
            result = BatchResult(urls=count, status=response.status)
    except urllib.error.HTTPError as error:
        # The error doubles as the response; close it to release the connection.
        with error:
            result = BatchResult(
                urls=count, status=error.code, error=str(error.reason or "")
            )
    except OSError as error:  # URLError, timeouts, refused connections
        result = BatchResult(urls=count, status=None, error=str(error))

    if result.ok:
        logger.info("IndexNow: submitted %d URL(s) for %s", count, payload["host"])
    else:
        logger.warning(
            "IndexNow: submission of %d URL(s) for %s failed (%s %s)",
            count,
            payload["host"],
            result.status or "no response",
            result.error,
        )
    return result
