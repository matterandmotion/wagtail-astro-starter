"""robots.txt for a site, rendered from its settings.

Staging sites allow all crawling and advertise no sitemap: pages carry noindex, and
crawlers must be able to fetch them to see it. Live sites get the full policy.
"""

from .crawlers import AI_SEARCH_AGENTS, AI_TRAINING_AGENTS
from .models.settings import CrawlerSettings, SiteStatusSettings, load_settings
from .resolve import default_site, production_origin

STAGING_ROBOTS_TXT = "User-agent: *\nAllow: /\n"

# The Content Signals Policy (CC0, https://contentsignals.org/), as published by
# Cloudflare. It gives the Content-Signal line its meaning, including the
# reservation of rights under EU copyright law.
CONTENT_SIGNALS_POLICY = """\
# As a condition of accessing this website, you agree to
# abide by the following content signals:

# (a)  If a content-signal = yes, you may collect content
# for the corresponding use.
# (b)  If a content-signal = no, you may not collect content
# for the corresponding use.
# (c)  If the website operator does not include a content
# signal for a corresponding use, the website operator
# neither grants nor restricts permission via content signal
# with respect to the corresponding use.

# The content signals and their meanings are:

# search: building a search index and providing search
# results (e.g., returning hyperlinks and short excerpts
# from your website's contents).  Search does not include
# providing AI-generated search summaries.
# ai-input: inputting content into one or more AI models
# (e.g., retrieval augmented generation, grounding, or other
# real-time taking of content for generative AI search
# answers).
# ai-train: training or fine-tuning AI models.

# ANY RESTRICTIONS EXPRESSED VIA CONTENT-SIGNALS ARE EXPRESS
# RESERVATIONS OF RIGHTS UNDER ARTICLE 4 OF THE EUROPEAN
# UNION DIRECTIVE 2019/790 ON COPYRIGHT AND RELATED RIGHTS
# IN THE DIGITAL SINGLE MARKET.
"""


def render_robots_txt(site=None):
    """The complete robots.txt body for ``site`` (default: the default site)."""
    site = site or default_site()
    status = load_settings(SiteStatusSettings, site)
    return build_robots_txt(
        status, load_settings(CrawlerSettings, site), production_origin(site, status)
    )


def build_robots_txt(status, crawlers, origin):
    """robots.txt from already loaded settings; ``origin`` is the production URL."""
    if not status.is_live:
        return STAGING_ROBOTS_TXT

    sections = []
    if crawlers.publish_content_signals:
        sections.append(CONTENT_SIGNALS_POLICY.rstrip("\n"))

    main_group = ["User-agent: *"]
    if crawlers.publish_content_signals:
        main_group.append(content_signal_line(crawlers))
    main_group.append("Allow: /")
    main_group.extend(f"Disallow: {path}" for path in crawlers.extra_disallow_paths)
    sections.append("\n".join(main_group))

    blocked = []
    if not crawlers.allow_ai_search:
        blocked.extend(AI_SEARCH_AGENTS)
    if not crawlers.allow_ai_training:
        blocked.extend(AI_TRAINING_AGENTS)
    if blocked:
        # One group with several User-agent lines (RFC 9309, section 2.1). A bot
        # that matches it ignores the * group, so it needs nothing else.
        sections.append(
            "\n".join([*(f"User-agent: {agent}" for agent in blocked), "Disallow: /"])
        )

    sections.append(f"Sitemap: {origin}/sitemap.xml")
    return "\n\n".join(sections) + "\n"


def content_signal_line(crawlers):
    def flag(value):
        return "yes" if value else "no"

    return (
        f"Content-Signal: search={flag(crawlers.content_signal_search)}, "
        f"ai-input={flag(crawlers.content_signal_ai_input)}, "
        f"ai-train={flag(crawlers.content_signal_ai_train)}"
    )
