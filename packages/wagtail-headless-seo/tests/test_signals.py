import pytest

from tests.conftest import ORIGIN
from wagtail_headless_seo.models import (
    CrawlerSettings,
    SeoSettings,
    SiteStatus,
    SiteStatusSettings,
)
from wagtail_headless_seo.signals import seo_settings_changed, site_status_changed


@pytest.fixture
def received():
    calls = []

    def seo_receiver(sender, **kwargs):
        calls.append(("seo", sender, kwargs))

    def status_receiver(sender, **kwargs):
        calls.append(("status", sender, kwargs))

    seo_settings_changed.connect(seo_receiver)
    site_status_changed.connect(status_receiver)
    yield calls
    seo_settings_changed.disconnect(seo_receiver)
    site_status_changed.disconnect(status_receiver)


def test_change_sends_signal_after_commit(
    site, received, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks() as callbacks:
        SeoSettings.objects.create(site=site, default_description="New.")
        assert received == []
    for callback in callbacks:
        callback()
    [(kind, sender, kwargs)] = received
    assert (kind, sender) == ("seo", SeoSettings)
    assert kwargs["site"] == site
    assert kwargs["changed_fields"] == ["default_description"]


def test_creating_defaults_and_saving_unchanged_send_nothing(
    site, received, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        settings = CrawlerSettings.for_site(site)
        settings.save()
        CrawlerSettings.objects.get(pk=settings.pk).save()
    assert received == []


def test_saving_a_loaded_object_reports_only_changed_fields(
    site, received, django_capture_on_commit_callbacks
):
    CrawlerSettings.objects.create(site=site)
    settings = CrawlerSettings.objects.get(site=site)
    settings.allow_ai_training = True
    settings.llms_summary = "A studio."
    with django_capture_on_commit_callbacks(execute=True):
        settings.save()
    [(_, sender, kwargs)] = received
    assert sender is CrawlerSettings
    assert kwargs["changed_fields"] == ["allow_ai_training", "llms_summary"]


def test_status_change_sends_both_signals(
    site, received, django_capture_on_commit_callbacks
):
    status = SiteStatusSettings.objects.create(site=site, production_url=ORIGIN)
    received.clear()
    status = SiteStatusSettings.objects.get(pk=status.pk)
    status.status = SiteStatus.LIVE
    with django_capture_on_commit_callbacks(execute=True):
        status.save()
    assert [call[0] for call in received] == ["seo", "status"]
    _, sender, kwargs = received[1]
    assert sender is SiteStatusSettings
    assert (kwargs["site"], kwargs["old"], kwargs["new"]) == (site, "staging", "live")
    assert received[0][2]["changed_fields"] == ["indexnow_key", "status"]


def test_receiver_errors_do_not_break_saving(
    site, django_capture_on_commit_callbacks, caplog
):
    def broken(sender, **kwargs):
        raise RuntimeError("boom")

    seo_settings_changed.connect(broken)
    try:
        with django_capture_on_commit_callbacks(execute=True):
            SeoSettings.objects.create(site=site, twitter_site="@example")
    finally:
        seo_settings_changed.disconnect(broken)
    assert SeoSettings.objects.filter(site=site, twitter_site="@example").exists()
    assert "boom" in caplog.text
