# Adding languages to a site

> **A guide, not shipped code.** The starter serves one language per site.
> Only a few sites need more, so multilingual support is left to the site
> repository that needs it. This page describes how to add it without
> breaking the starter's invariants (fail-closed builds, additive contract
> changes, a `cacheKey` per page). Expect to merge starter releases by hand
> in the files you change.

## What is already in place

- Wagtail models every page with a locale. The backend sends it as
  `entry.locale` (`page.locale.language_code`), and `globals.site.language`
  is the locale of the site's root page.
- The frontend sets `<html lang>` from the entry's locale (falling back to
  the site language) and formats dates with it.
- The SEO package uses the page's locale for JSON-LD `inLanguage`.
- Paths come from the backend; the frontend renders whatever paths the
  manifest lists through one catch-all route.

What is not: `WAGTAIL_I18N_ENABLED` is `False`, `LANGUAGES` has one entry,
and `headless/paths.py` only treats pages under the default site's root page
as routable.

## 1. Choose the URL scheme

| Scheme | Example | Notes |
| --- | --- | --- |
| default language without prefix | `/about/`, `/bn/about/` | existing URLs stay; usual for a site that adds a language later |
| every language prefixed | `/en/about/`, `/bn/about/` | symmetrical; `/` needs a redirect to one language |

Either way, no page directly under a home page may take a language code as
its slug: without a prefix for the default language, an English page with
the slug `bn` would claim `/bn/`, the Bangla home page. Reserve the codes in
`validate_child_slug()` in `backend/core/validators.py`. The page editor,
the copy form, `BasePage.clean()` and the move hook all call it, so one
change covers them all:

```python
# backend/core/validators.py
from django.conf import settings


def validate_child_slug(slug: str, parent) -> None:
    """Reject reserved slugs and language codes directly under a home page."""
    language_codes = {code for code, _name in settings.WAGTAIL_CONTENT_LANGUAGES}
    if parent is None or not (is_reserved_top_level_slug(slug) or slug in language_codes):
        return
    if parent.is_site_root():
        raise ValidationError(...)  # as in the existing function
```

Do not add the codes to `RESERVED_TOP_LEVEL_SLUGS` or to
`RESERVED_SEGMENTS` in `frontend/src/lib/routes.ts`. Those lists mean "the
website serves this path itself", not "no page may take this slug": the
redirects serializer would leave out every redirect under `/bn/`
(`_served_by_website()`), and `pathParam()` would fail the build for every
translated page.

## 2. Backend settings and locales

```python
# backend/config/settings/base.py
WAGTAIL_I18N_ENABLED = True
LANGUAGE_CODE = "en"
LANGUAGES = WAGTAIL_CONTENT_LANGUAGES = [("en", "English"), ("bn", "Bangla")]

INSTALLED_APPS += ["wagtail.locales"]  # Settings › Locales in the admin
```

Create the locales in **Settings › Locales**. Each language gets its own
copy of the home page as a root (siblings under Wagtail's root); the default
Wagtail site keeps pointing at the default language's home page. The
translation action of either workflow (below) creates the copy and does not
check `pages.HomePage.max_count = 1`, which only limits **Add child page**.
To create home pages by hand instead, raise `max_count` to the number of
languages.

## 3. Pick a translation workflow

Both options produce ordinary pages in another locale tree, which is all the
headless API needs.

- **`wagtail.contrib.simple_translation`** (part of Wagtail): a "Translate"
  action copies a page, or a whole subtree, into another locale as a draft;
  editors translate it in the normal page editor. Nothing keeps the copies
  in sync with the source. Enough for small sites with occasional changes.
- **`wagtail-localize`**: a field-by-field translation editor that tracks
  changes to the source, PO file export and import, and optional machine
  translation. Version 1.15 requires Wagtail 7.4 or newer and Django 5.2 or
  newer. Before adopting it, check that it supports every
  Wagtail LTS the site will run (the [version policy](../UPGRADING.md)).

Snippets that hold translatable text (such as `pages.Person`) need
`TranslatableMixin`; existing rows need Wagtail's bootstrap migration
(`BootstrapTranslatableMixin`). Site settings (navigation, footer) are not
translatable: move per-language menus into translatable snippets, or add one
menu per locale.

## 4. Routable pages and paths

Paths are computed in `backend/headless/paths.py`. Its callers
(`headless/snapshots.py`, `headless/dependencies.py`,
`headless/api/views.py` for previews, and the entry, page, redirect, link
and rich text serializers in `headless/serializers/`) pass the default
site's root page to it or let it default to that root, so teach these
functions about locale roots rather than changing every caller:

- `routable_pages()`: include descendants of every translation of the root
  (`root.get_translations(inclusive=True)`), not only the default one.
- `path_from_url_path()` / `page_path()`: compute the path relative to the
  root of the page's own locale and add that locale's prefix.
  `Site.get_site_root_paths()` already lists each translated root with its
  `url_path` and language code when `WAGTAIL_I18N_ENABLED` is on.
- `routable_lookup()` and `breadcrumbs()`: the same, per locale root.
- `seo_page_path()` (the SEO package's `PAGE_PATH_RESOLVER`) calls
  `page_path()`, so canonical URLs, JSON-LD and IndexNow get the prefixed
  paths too. Each translation is canonical to itself; never canonicalize a
  translation to its source.

The reserved-slug check already applies under every translated root
(Wagtail's `is_site_root()` includes translations of a site root). Add tests
next to the existing ones in `backend/tests/` for paths, the manifest and
reserved slugs per locale.

## 5. Contract additions

All additive, so no `schema_version` bump: add them on the backend,
regenerate the fixtures, then use them in the frontend.

- **Alternates**: a new `seo.alternates` field on each entry, for example
  `[{"hreflang": "en", "href": "https://www.example.com/about/"},
  {"hreflang": "bn", "href": "https://www.example.com/bn/about/"},
  {"hreflang": "x-default", "href": "https://www.example.com/about/"}]`,
  listing only live translations. Absolute URLs, like `canonical`.
- **Per-language globals**: navigation, footer text and the llms.txt summary
  per locale, for example a new `locales` object keyed by language code,
  while the existing fields keep holding the default language.

Alternates make a page's payload depend on its translations. Declare that so
invalidation follows: return the page's translations from
`PageSerializer.embedded_in()` (a translation published, unpublished or
moved then re-snapshots its siblings), and add a test to
`tests/test_invalidation.py`.

Per-language globals are part of the one globals hash, so a menu change in
any language re-renders every page. That is fine for a few languages. To
avoid it, give each locale its own hash and build the `cacheKey` from the
entry hash and its locale's globals hash (`pageCacheKey()` in
`frontend/src/lib/routes.ts`).

## 6. Frontend

- **Routing**: nothing to change. The catch-all route renders `/bn/about/`
  like any other path, because paths come from the backend. Astro's `i18n`
  config is not needed; leave it out.
- **Schemas**: add the new fields to `src/lib/cms/schemas.ts`, then run
  `pnpm contract:check`.
- **Head**: render `<link rel="alternate" hreflang="…" href="…">` for each
  alternate in `src/components/Seo.astro`.
- **Sitemap**: in `sitemapChunk()` (`src/lib/outputs.ts`), add the
  `xmlns:xhtml="http://www.w3.org/1999/xhtml"` namespace and an
  `<xhtml:link rel="alternate" hreflang="…" href="…"/>` per alternate in each
  `<url>`.
- **Navigation and footer**: pick the entry's locale in `Header.astro` and
  `Footer.astro`; add a language switcher from the alternates.
- **llms.txt**: lists pages of every language; group them by locale if that
  reads better.
- **404**: the site has one 404 page, in the default language.
- **Forms**: unchanged. A translated form page is its own form with its own
  fields, labels and recipients.

## 7. SEO package considerations

- Page-level output already follows the page: `inLanguage`, canonical URL
  and sitemap hints are per page.
- Site settings (Search & social, Organization, AI & crawlers, Site status)
  are per Wagtail site, not per locale: the title template, default
  description, organization description and llms.txt text exist once. Keep
  them in the default language, or add per-locale overrides in the site's
  backend (for example, in the per-language globals above). Do not fork the
  package for it; if a per-locale feature is broadly useful, add it to the
  package upstream.
- The package treats only the site's root page (`site.root_page_id`) as the
  home page, so a translated home page gets the normal title template
  instead of the home title template, and its page node has no `about` link
  to the organization. Set an SEO title on each translated home page, or
  handle it in `headless/seo.py`.
- robots.txt and IndexNow need no changes: they work on paths.

## 8. Check before launch

- `pnpm build` against the real backend: every translation appears in the
  manifest with its prefixed path, `check:links` passes, `check:seo` passes.
- Publishing a translation re-renders its siblings (their alternates
  changed) and nothing else.
- Each page's source has `lang`, a self-canonical URL and the full set of
  alternates; the sitemap lists the alternates too.
