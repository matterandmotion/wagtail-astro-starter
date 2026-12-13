"""Robots.txt tokens of AI crawlers, grouped by what the operator says they are for.

Checked against each operator's own documentation in December 2026. Re-check when
upgrading: operators add and rename bots, and an outdated name silently stops
blocking anything.

- OpenAI: https://developers.openai.com/api/docs/bots
- Anthropic: https://support.claude.com/en/articles/8896518
- Perplexity: https://docs.perplexity.ai/guides/bots
- Google: https://developers.google.com/crawling/docs/google-extended
- Apple: https://support.apple.com/en-us/119829
- Meta: https://developers.facebook.com/docs/sharing/webmasters/web-crawlers/
- Amazon: https://developer.amazon.com/amazonbot
- Mistral: https://docs.mistral.ai/robots
- DuckDuckGo: https://duckduckgo.com/duckduckgo-help-pages/results/duckassistbot
- Common Crawl: https://commoncrawl.org/ccbot
- Bytespider (ByteDance) has no public documentation; it is listed because it is
  widely reported to crawl for training.
"""

# Bots that fetch pages to answer a question or cite the page in an AI search
# result. Blocking them removes the site from those answers.
AI_SEARCH_AGENTS = (
    "OAI-SearchBot",
    "ChatGPT-User",
    "Claude-SearchBot",
    "Claude-User",
    "PerplexityBot",
    "Perplexity-User",
    "DuckAssistBot",
    "meta-webindexer",
    "meta-externalfetcher",
    "MistralAI-Index",
    "MistralAI-User",
    "Amzn-SearchBot",
    "Amzn-User",
)

# Bots (and robots.txt-only control tokens) whose crawl feeds model training.
# Blocking them does not affect search: Google-Extended, for example, has no
# effect on Google Search inclusion or ranking.
AI_TRAINING_AGENTS = (
    "GPTBot",
    "ClaudeBot",
    "Google-Extended",
    "Applebot-Extended",
    "meta-externalagent",
    "Amazonbot",
    "MistralAI-Training",
    "CCBot",
    "Bytespider",
    # The shared training opt-out token from the IETF AI Preferences work. Google
    # documents it and plans to honour it from early 2027 (as if Google-Extended
    # were disallowed); listing it now costs nothing for crawlers that ignore it.
    "__usage_ai-training",
)
