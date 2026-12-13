# wagtail-headless-seo

SEO, GEO (generative engine) and AEO (answer engine) controls for **headless**
Wagtail sites. Editors get search and social fields with live previews, site-wide
settings and a go-live checklist. Your frontend gets ready-to-render JSON: titles,
meta tags, linked JSON-LD, robots.txt, llms.txt text and sitemap hints.

The package renders no HTML pages and adds no URLs to your site. You call its
functions from your own API and send the result to the frontend.

## Requirements

- Python 3.10 or newer
- Wagtail 7.4 LTS or newer (tested on 7.4 and 8.1), with
  `wagtail.contrib.settings`
- Django 5.2 or newer, as supported by your Wagtail version

## Installation

```console
pip install wagtail-headless-seo
```

Add the app next to Wagtail's settings app, then run `python manage.py migrate`:

```python
INSTALLED_APPS = [
    # ...
    "wagtail_headless_seo",
    "wagtail.contrib.settings",
    # ...
]
```

A system check (`wagtail_headless_seo.E001`) reports a missing
`wagtail.contrib.settings`.

## Page models

Add `SeoMixin` before `Page` and use its ready-made promote panels:

```python
from django.db import models
from wagtail.models import Page
from wagtail_headless_seo.models import SeoMixin


class StandardPage(SeoMixin, Page):
    intro = models.TextField(blank=True)
    image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    promote_panels = SeoMixin.seo_panels

    def get_seo_image(self):
        return self.image

    def get_seo_description_fallback(self):
        return self.intro
```

The mixin reuses Wagtail's `seo_title` and `search_description` and adds:

| Field                | Purpose                                                     |
| -------------------- | ----------------------------------------------------------- |
| `social_title`       | Title when the page is shared                               |
| `social_description` | Text when the page is shared                                |
| `social_image`       | Image when the page is shared                               |
| `robots_index`       | Untick for `noindex`; also leaves the page out of the sitemap and llms.txt |
| `robots_follow`      | Untick for `nofollow`                                       |
| `canonical_url`      | A path (`/other/`) or full URL, only for duplicate pages    |

`seo_panels` has three groups: *For search engines*, *For social media* and
*Indexing*. Character counters (about 60 characters for the title, 160 for the
description) are guidance, not limits. The search result preview and the social
card preview update as the editor types, and follow Wagtail's light and dark
themes. Previews show the original image file, so they create no renditions.

If you use Wagtail 8.1's swappable base page (`WAGTAILCORE_PAGE_MODEL`), keep
`seo_title` and `search_description` on it: the mixin and its panels expect them.

### Extension points

Override these per page model:

| Name                               | Default     | Use                                                                  |
| ---------------------------------- | ----------- | -------------------------------------------------------------------- |
| `seo_page_type`                    | `"WebPage"` | schema.org type of the page node: `"AboutPage"`, `"ContactPage"`, `"CollectionPage"`, … |
| `seo_og_type`                      | `"website"` | Open Graph type, such as `"article"`                                  |
| `get_seo_image()`                  | `None`      | The page's main image                                                 |
| `get_seo_description_fallback()`   | `""`        | Text to use when `search_description` is empty                        |
| `get_seo_sitemap_images()`         | social and main image | Images listed for the page in the sitemap                   |
| `get_structured_data_nodes(context)` | `[]`      | Extra JSON-LD nodes, such as an Article and its author                |
| `get_faq_items()`                  | `[]`        | `(question, answer)` pairs visible on the page                        |

`context` is a `SeoContext` with `site`, `origin`, `path`, `page_url`,
`language`, the `@id`s of the shared nodes (`organization_id`, `website_id`,
`webpage_id`, `breadcrumb_id`) and the helpers `absolute_url()` and
`image_object()`. Build nodes with `wagtail_headless_seo.jsonld`:

```python
from wagtail_headless_seo import jsonld


class ArticlePage(SeoMixin, Page):
    seo_og_type = "article"

    def get_structured_data_nodes(self, context):
        author = jsonld.person(
            id=jsonld.person_id(context.origin, self.author.pk),
            name=self.author.name,
            works_for=jsonld.ref(context.organization_id),
        )
        article = jsonld.article(
            context.page_url,
            origin=context.origin,
            headline=self.title,
            image=context.image_object(self.image),
            date_published=self.date,
            author=jsonld.ref(author["@id"]),
            language=context.language,
        )
        return [article, author]
```

When `get_faq_items()` returns questions, the page node gets the `FAQPage` type
(alongside a specific `seo_page_type`) with the questions as `mainEntity`. Only
return questions and answers that are visible on the page.

## Output

```python
from wagtail_headless_seo.serializers import page_seo, site_identity, site_seo

page_seo(page)  # PageSeo: per-page title, meta, JSON-LD, sitemap hints
site_seo(site)  # globals.seo: site-wide JSON-LD, robots.txt, llms.txt text
site_identity(site)  # {"name", "status", "production_url", "language"}
```

`site` defaults to the page's site, or the default site. All three only read:
settings that were never saved are read with their defaults, and no rows or
renditions are created. The JSON-LD values are plain dicts; put the site and page
nodes together in one `@graph`.

### How page values are resolved

| Value               | Resolution                                                                                         |
| ------------------- | -------------------------------------------------------------------------------------------------- |
| `title`             | `seo_title` as written; otherwise the page title in the site's title template. The home page uses the home title template, or the site name alone when that is blank. |
| `description`       | `search_description` → `get_seo_description_fallback()` → the site's default description            |
| `canonical`         | `canonical_url` (made absolute) → production URL + page path                                      |
| `robots`            | `robots_index` and `robots_follow`                                                                 |
| `og.title`          | `social_title` → `seo_title` → page title                                                          |
| `og.description`    | `social_description` → `description`                                                               |
| `og.image`          | `social_image` → `get_seo_image()` → the site's default share image                                |
| `sitemap.include`, `llms.include` | `robots_index`, and the canonical URL is the page's own                              |
| `sitemap.images`    | `get_seo_sitemap_images()`                                                                         |
| `sitemap.lastmod`   | `last_published_at` (null for a page that was never published)                                    |

Page URLs use the site's production URL (see *Site status*) and the page path
relative to the site root. Until a production URL is set, the Wagtail site's
root URL is used.

JSON-LD nodes link to each other by `@id`: `{production_url}/#organization`,
`{production_url}/#website`, `{page_url}#webpage` and `{page_url}#breadcrumb`.
Empty properties are left out. The breadcrumb skips unpublished ancestors and is
only added below the home page. The page node's `primaryImageOfPage` is the main
image (`get_seo_image()`) only: structured data describes what the page shows, so
the social image and the default share image are not used there.

### Images

Images are serialized as
`{"id", "src", "width", "height", "alt", "focal_point"}`. The default uses the
original file URL, the image's description as alt text (empty, meaning
decorative, when there is none) and the focal point centre as 0–1 fractions.
Replace it to point at your own image service:

```python
WAGTAIL_HEADLESS_SEO = {"IMAGE_SERIALIZER": "myproject.images.serialize_image"}
```

The callable takes `(image, *, alt=None)` and returns the same shape.

## Settings

Four site settings appear under **Settings** in the admin, next to each other:

- **Search & social** (`SeoSettings`): title template (default
  `{page_title} | {site_name}`), home title template (default: the site name
  alone), default description, default share image, X handle and verification
  codes for Google, Bing and Facebook.
- **Organization** (`OrganizationSettings`): schema.org type, names,
  description, logo, founding date, email, telephone in international format
  (`+12025550123`), a structured postal address with an ISO 3166-1 country
  code, and profile URLs. Local business types also get coordinates, opening
  hours and a price range.
- **AI & crawlers** (`CrawlerSettings`): whether AI search and answer bots may
  crawl (default yes), whether AI training bots may crawl (default no), the
  [Content Signals](https://contentsignals.org/) line (default
  `search=yes, ai-input=yes, ai-train=no`), extra disallowed paths, and the
  llms.txt summary and details.
- **Site status** (`SiteStatusSettings`): staging or live, the production URL
  (an `https://` origin) and the IndexNow key. The status is read-only here;
  change it on the go-live checklist.

Read them in your own code like any Wagtail site setting, with
`SeoSettings.for_site(site)`. (That creates a row with the defaults when there
is none; the package's own functions never do.)

### Go-live checklist

**Settings › Go-live checklist** lists checks for the site and has the
**Go live** and **Return to staging** buttons. Users need permission to change
the site status settings, for that site or for all sites. Going live requires
every *required* check to pass, and generates the IndexNow key.

Built-in checks: production URL (required), organization name, default
description and default share image. Add your own with a hook that returns a
check, a list of checks or `None`:

```python
from wagtail import hooks
from wagtail_headless_seo.go_live import GoLiveCheck


@hooks.register("register_seo_go_live_check")
def contact_form_has_recipient(site):
    return GoLiveCheck(
        label="The contact form sends email to someone",
        passed=ContactPage.objects.filter(to_address__gt="").exists(),
        required=True,
        help_text="Set a recipient on the contact page.",
    )
```

While a site is in staging, a banner on every admin page says so and links to
the checklist. The login page shows it too, so it counts sites instead of
naming them: a site that has not launched may not be public yet.

## robots.txt

```python
from wagtail_headless_seo.robots import render_robots_txt

render_robots_txt(site)
```

`site_seo()` also includes it as `robots_txt`.

- **Staging**: allow everything, with no sitemap. Pages carry `noindex`, and
  crawlers must fetch them to see it.
- **Live**: the Content Signals policy and line, extra disallowed paths, one
  group that blocks the AI bots you have turned off, and
  `Sitemap: {production_url}/sitemap.xml`.

Bot names come from each operator's documentation and are listed in
`wagtail_headless_seo/crawlers.py` with their sources. Operators add and rename
bots, and a stale name silently blocks nothing, so the list is checked for each
release.

## IndexNow

```python
from wagtail_headless_seo import indexnow

result = indexnow.submit(["/about/", "https://www.example.com/news/"], site=site)
result.ok  # every batch was accepted
result.submitted  # number of URLs accepted
result.skipped  # "not_live", "not_configured" or "no_urls" when nothing was sent
```

Only live sites submit. Paths are made absolute on the production URL, URLs on
other hosts are left out, and duplicates are removed. URLs are sent in batches
of up to 10,000. HTTP and network errors are logged and reported in the result,
never raised. Serve the key at `{production_url}/{key}.txt` (it is
`indexnow_key` in `site_seo()`).

## Signals

Both signals are sent after the saving transaction commits. A receiver that
raises is logged and does not undo the save.

```python
from wagtail_headless_seo.signals import seo_settings_changed, site_status_changed
```

- `seo_settings_changed(sender, instance, site, changed_fields)`: a settings
  object was saved with different values. Saving unchanged values, or Wagtail
  creating a row with the defaults, sends nothing.
- `site_status_changed(sender, instance, site, old, new)`: the site moved
  between `"staging"` and `"live"`. `seo_settings_changed` is sent too.

### What to regenerate

If you store generated output (static builds, cached API responses), regenerate:

| Change                                            | Affects                                       |
| ------------------------------------------------- | --------------------------------------------- |
| `SeoSettings`                                     | every page and `site_seo()`                   |
| `SiteStatusSettings` (status or production URL)   | every page, `site_seo()` and `site_identity()` |
| `OrganizationSettings`, `CrawlerSettings`         | `site_seo()`                                  |
| A page                                            | that page, and its descendants' breadcrumbs if its title or slug changed |
| An image (file, focal point, description)         | pages and settings that use it                |
| The Wagtail `Site` (name, hostname, root page)    | everything; listen to the `Site` model's `post_save` |

## Configuration

All keys of the optional `WAGTAIL_HEADLESS_SEO` setting:

| Key                  | Default                                       | Meaning                                         |
| -------------------- | --------------------------------------------- | ----------------------------------------------- |
| `IMAGE_SERIALIZER`   | `"wagtail_headless_seo.images.serialize_image"` | `(image, *, alt=None) -> dict`                |
| `PAGE_PATH_RESOLVER` | `"wagtail_headless_seo.paths.default_page_path"` | `(page, site) -> str \| None`: the page path on the site, or `None` if the page is not on it |
| `INDEXNOW_ENDPOINT`  | `"https://api.indexnow.org/indexnow"`         | Where `indexnow.submit()` posts                 |
| `INDEXNOW_TIMEOUT`   | `10`                                          | Seconds per request                             |

Values may be dotted paths or callables.

## Development

```console
uv run ruff check .
uv run ruff format --check .
uv run pytest                                                          # latest Wagtail
uv run --with "wagtail>=7.4,<7.5" --with "django>=5.2,<5.3" pytest     # Wagtail 7.4 LTS
```

## License

MIT. See [LICENSE](LICENSE).
