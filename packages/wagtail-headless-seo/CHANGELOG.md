# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0]

First release.

### Added

- `SeoMixin` for page models: social title, description and image, robots
  index and follow, canonical URL, and `seo_panels` with character counters, a
  search result preview and a social card preview.
- Site settings: Search & social, Organization (structured address, E.164
  telephone, opening hours), AI & crawlers (AI search and training bots,
  Content Signals, llms.txt text) and Site status (staging or live, production
  URL, IndexNow key).
- Page titles from the site's title template; the home page title is the
  site name alone unless a home title template is set.
- `page_seo()`, `site_seo()` and `site_identity()` serializers, with linked
  JSON-LD builders in `wagtail_headless_seo.jsonld`. A page node's
  `primaryImageOfPage` is the page's own main image (`get_seo_image()`), never
  a social or default share image the page does not show.
- `render_robots_txt()` for staging and live sites.
- `indexnow.submit()` for live sites, batched and never raising.
- `seo_settings_changed` and `site_status_changed` signals, sent after commit.
- Go-live checklist with the `register_seo_go_live_check` hook, and a staging
  banner in the admin.
- Pluggable image serializer and page path resolver.
- Support for Wagtail 7.4 LTS and 8.1, Django 5.2 to 6.1, Python 3.10 to 3.14.

[Unreleased]: https://github.com/matterandmotion/wagtail-headless-seo/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/matterandmotion/wagtail-headless-seo/releases/tag/v0.1.0
