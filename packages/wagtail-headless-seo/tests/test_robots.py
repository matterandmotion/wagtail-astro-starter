import pytest

from tests.conftest import ORIGIN
from wagtail_headless_seo.crawlers import AI_SEARCH_AGENTS, AI_TRAINING_AGENTS
from wagtail_headless_seo.models import CrawlerSettings
from wagtail_headless_seo.robots import (
    CONTENT_SIGNALS_POLICY,
    STAGING_ROBOTS_TXT,
    render_robots_txt,
)


def groups(robots_txt):
    """Map each group's first User-agent line to its full set of lines."""
    result = {}
    for block in robots_txt.split("\n\n"):
        lines = [line for line in block.splitlines() if not line.startswith("#")]
        if lines and lines[0].startswith("User-agent:"):
            result[lines[0]] = lines
    return result


def test_staging_allows_everything_and_has_no_sitemap(production, site):
    CrawlerSettings.objects.create(
        site=site, allow_ai_search=False, extra_disallow="/private/"
    )
    assert render_robots_txt(site) == "User-agent: *\nAllow: /\n"
    assert render_robots_txt(site) == STAGING_ROBOTS_TXT


def test_live_defaults(live):
    robots_txt = render_robots_txt(live)
    assert robots_txt.startswith(CONTENT_SIGNALS_POLICY.rstrip("\n") + "\n\n")
    assert robots_txt.endswith(f"\n\nSitemap: {ORIGIN}/sitemap.xml\n")

    found = groups(robots_txt)
    assert found["User-agent: *"] == [
        "User-agent: *",
        "Content-Signal: search=yes, ai-input=yes, ai-train=no",
        "Allow: /",
    ]
    training = found[f"User-agent: {AI_TRAINING_AGENTS[0]}"]
    assert training == [
        *(f"User-agent: {agent}" for agent in AI_TRAINING_AGENTS),
        "Disallow: /",
    ]
    for agent in AI_SEARCH_AGENTS:
        assert f"User-agent: {agent}\n" not in robots_txt


def test_live_blocking_search_and_allowing_training(live):
    CrawlerSettings.objects.create(
        site=live,
        allow_ai_search=False,
        allow_ai_training=True,
        content_signal_ai_input=False,
        content_signal_ai_train=True,
        extra_disallow="/thank-you/\n\n  /drafts/  \n",
    )
    found = groups(render_robots_txt(live))
    assert found["User-agent: *"] == [
        "User-agent: *",
        "Content-Signal: search=yes, ai-input=no, ai-train=yes",
        "Allow: /",
        "Disallow: /thank-you/",
        "Disallow: /drafts/",
    ]
    assert found[f"User-agent: {AI_SEARCH_AGENTS[0]}"] == [
        *(f"User-agent: {agent}" for agent in AI_SEARCH_AGENTS),
        "Disallow: /",
    ]
    assert f"User-agent: {AI_TRAINING_AGENTS[0]}" not in found


def test_live_allowing_all_bots_without_content_signals(live):
    CrawlerSettings.objects.create(
        site=live,
        allow_ai_training=True,
        publish_content_signals=False,
    )
    assert render_robots_txt(live) == (
        f"User-agent: *\nAllow: /\n\nSitemap: {ORIGIN}/sitemap.xml\n"
    )


@pytest.mark.parametrize("agents", [AI_SEARCH_AGENTS, AI_TRAINING_AGENTS])
def test_agent_lists_are_unique_and_disjoint(agents):
    assert len(set(agents)) == len(agents)
    assert not set(AI_SEARCH_AGENTS) & set(AI_TRAINING_AGENTS)
