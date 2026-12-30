# Headless content contract (schema version 1)

This is the interface between the Wagtail backend (`backend/`) and the Astro
frontend (`frontend/`). The backend is the source of truth for data; the
frontend's zod schemas (`frontend/src/lib/cms/schemas.ts`) are the source of
truth for validation. CI checks both against each other:

- `uv run python manage.py export_contract_fixtures` writes real responses
  to `contract/fixtures/*.json`, from the demo content in a throwaway
  database, plus an `edge-cases/` set seeded with every odd value the admin
  accepts; a backend test fails if the committed files are out of date;
- the frontend validates every fixture with its zod schemas
  (`pnpm contract:check`).

Rules for changing this contract:

1. Changes are **additive and backend-first**: add the field on the backend,
   regenerate fixtures, then teach the frontend to use it.
2. Removing or renaming a field, or changing its meaning, bumps
   `schema_version`. The frontend refuses to build against a schema version it
   does not know (fail-closed).
3. Any field the frontend renders must be validated by the zod schema. Unknown
   extra fields are allowed (ignored) so the backend can ship first.

## Conventions

- **Base URL:** `{CMS_URL}/api/headless/v1/`.
- **Auth:** every endpoint except form submissions requires
  `Authorization: Bearer {HEADLESS_BUILD_TOKEN}`. `preview` and `globals`
  also accept the narrower `HEADLESS_PREVIEW_TOKEN`, which is what the
  frontend Worker holds at runtime (as its `CMS_PREVIEW_TOKEN` secret), so
  the Worker never has the build token. Wrong or missing token → 401.
- **Format:** JSON, UTF-8. Responses carry `Cache-Control: no-store`.
- **Errors:** non-2xx with body `{"error": {"code": "…", "message": "…"}}`
  (form intake adds `fields` for `invalid_data`). Codes in use:
  `unauthorized` (401), `method_not_allowed` (405, with an `Allow` header,
  checked before the token), `missing_ids`, `too_many_ids`,
  `invalid_request`, `invalid_content_type`, `invalid_token` (400),
  `preview_not_found`, `not_in_site` (404), `server_error` (500), and
  the form intake codes listed under that endpoint. The backend never answers
  200 with partial data. The frontend treats every
  non-2xx, timeout, malformed JSON or schema failure as a build failure (after
  retries for network errors and 5xx on GET requests). Endpoint paths have
  no trailing slash: `manifest/` is not an API route and answers an HTML 404
  without the error body.
- **Hashes:** lowercase hex SHA-256 of the canonical JSON of the object
  *without* its own `hash` key (for globals and redirects that includes
  `schema_version`). The frontend only compares hashes, never recomputes
  them: `json.dumps(obj, sort_keys=True,
  separators=(",", ":"), ensure_ascii=False)` encoded as UTF-8.
- **Paths:** site-relative, always start and end with `/` (home is `/`). No
  host names appear in paths, so the same build works on a staging host and on
  the production host.
- **Absolute URLs** appear only where the web requires them (canonical,
  JSON-LD `@id`/`url` and image URLs such as `contentUrl`, robots.txt
  `Sitemap:` line). They use `site.production_url`.
- **Media:** files are referenced by site-relative paths under `/media/`
  (`/media/original_images/…`, `/media/documents/…`), made absolute only
  inside JSON-LD. The R2 object key equals the path without the leading
  slash. The backend never emits R2 URLs or rendition URLs.
- **Dates:** ISO 8601. Datetimes in UTC with `Z`; plain dates as `YYYY-MM-DD`.
- **Entry ids:** opaque strings, currently `page:{pk}`.
- **Types:** Wagtail model labels, e.g. `pages.StandardPage`.
- **Reserved top-level slugs** (the backend refuses them for children of the
  home page because the frontend owns these paths): `api`, `media`, `cdn-cgi`,
  `404`, `500`, and every slug starting with `_` (`_astro`, and Cloudflare's
  `_headers` / `_redirects`).
- **Frontend URLs** use trailing slashes like every page
  (`trailingSlash: 'always'`): the preview route is `/api/preview/` and the
  form endpoint is `/api/forms/{id}/`. Media URLs (`/media/…`) are files and
  have no trailing slash.

## Endpoints

### `GET manifest`

One row per routable, live entry. Cheap: served from stored snapshots. Before
answering, the backend regenerates any snapshot marked dirty, so the manifest
is never older than the content.

```json
{
  "schema_version": 1,
  "generated_at": "2026-12-14T10:00:00Z",
  "full_rebuild_token": "1:4",
  "globals_hash": "9f2c…",
  "redirects_hash": "51ab…",
  "count": 3,
  "entries": [
    {"id": "page:3", "hash": "a1b2…", "path": "/", "type": "pages.HomePage"},
    {"id": "page:4", "hash": "c3d4…", "path": "/about/", "type": "pages.StandardPage"},
    {"id": "page:7", "hash": "e5f6…", "path": "/contact/", "type": "pages.FormPage"}
  ]
}
```

- `count` equals `entries.length`; the frontend checks it and also checks that
  the stored collection has exactly `count` items after syncing.
- `full_rebuild_token` changes when an editor clicks **Full rebuild**, when
  the site goes live or back to staging, or when the backend's serializer
  version changes. The frontend build wrapper runs a full (`--force`) build
  when it differs from the last successful build.
- A manifest with zero entries is an error on the frontend (a site always has
  a home page).

### `GET entries?ids=page:3,page:4`

Batch fetch, at most 100 ids per request. The frontend fetches only entries
whose hash differs from what its content store holds.

```json
{
  "schema_version": 1,
  "items": [ /* Entry objects, see below */ ],
  "missing": ["page:99"]
}
```

`missing` lists requested ids that are not (or no longer) live. The frontend
fails the build if any requested id is missing; the unpublish that caused it
has queued another build anyway.

### `GET globals`

Everything that is shared by all pages. Its `hash` is part of every page's
`cacheKey`, so any change here re-renders every page. Keep things out of here
that do not affect page HTML (redirects have their own endpoint for that
reason). The exceptions are `seo.robots_txt`, `seo.llms` and
`seo.indexnow_key`, which only feed robots.txt, llms.txt and the IndexNow
key file: changing them re-renders every page too.

```json
{
  "schema_version": 1,
  "hash": "9f2c…",
  "site": {
    "name": "Example Co",
    "status": "staging",
    "production_url": "https://www.example.com",
    "language": "en"
  },
  "seo": {
    "site_name": "Example Co",
    "default_og_image": null,
    "twitter_site": null,
    "verification": {"google": null, "bing": null, "facebook": null},
    "jsonld": [
      {"@type": "ProfessionalService", "@id": "https://www.example.com/#organization", "name": "Example Co", "url": "https://www.example.com/"},
      {"@type": "WebSite", "@id": "https://www.example.com/#website", "name": "Example Co", "url": "https://www.example.com/", "publisher": {"@id": "https://www.example.com/#organization"}}
    ],
    "robots_txt": "User-agent: *\nAllow: /\n",
    "llms": {"summary": "Example Co is a design studio in Dhaka.", "details": ""},
    "indexnow_key": null
  },
  "tracking": {
    "ga4": null,
    "gtm": null,
    "meta_pixel": null,
    "consent": {
      "enabled": false,
      "message": "We use cookies to measure how the site is used.",
      "accept_label": "Accept",
      "reject_label": "Decline",
      "policy": null
    }
  },
  "images": {"quality": 85},
  "navigation": {
    "primary": [
      {"label": "About", "href": "/about/", "external": false, "children": []}
    ],
    "footer": []
  },
  "footer": {
    "text": [{"kind": "html", "html": "<p>© Example Co</p>"}],
    "social": [{"platform": "instagram", "url": "https://instagram.com/example"}]
  }
}
```

- `site.status` is `"staging"` or `"live"`. Staging means: every page gets
  `noindex, nofollow` (meta tag and `X-Robots-Tag`), no tracking scripts, no
  IndexNow key file, and `robots_txt` has no `Sitemap:` line (crawling stays
  allowed so crawlers can see the noindex).
- `seo.robots_txt` is the complete robots.txt body, already correct for the
  current status and crawler settings. The frontend serves it verbatim.
- `seo.indexnow_key` is non-null only when the site is live; the frontend then
  serves `/{key}.txt` containing the key.
- `tracking.ga4` matches `^G-[A-Z0-9]+$`, `tracking.gtm` matches
  `^GTM-[A-Z0-9]+$`, `tracking.meta_pixel` matches `^[0-9]{6,20}$`. The backend
  validates on save; the frontend validates again and fails the build on a bad
  value. There is no free-form script field.
- `tracking.consent.policy` is a Link or null.
- `navigation.primary` and `navigation.footer` items share one shape:
  `{"label", "href", "external", "children": [...]}` with one level of
  children (footer items always have empty `children`).
- `site.production_url` falls back to the Wagtail site's root URL while a
  site is in staging without a production URL (going live requires one).
- `tracking.consent.enabled` defaults to `false`. When true, trackers load only
  after consent (Google Consent Mode v2 defaults to denied).
- `images.quality` is 50–100; used by the frontend for image transformation
  URLs.

### `GET redirects`

```json
{
  "schema_version": 1,
  "hash": "51ab…",
  "items": [
    {"from": "/old-about/", "to": "/about/", "status": 301},
    {"from": "/promo/", "to": "https://partner.example.org/", "status": 302}
  ]
}
```

`from` is a percent-encoded site path; `to` is a site path or an external
http(s) URL; `status` is 301 for a permanent redirect, else 302. Cloudflare
applies `_redirects` even when a page exists at the source, so the backend
applies Wagtail's "the page wins" rule itself and leaves out (listing them
for editors in the admin): redirects whose source is a live page path or a
path the website serves itself (reserved top-level paths, `/robots.txt`,
`/llms.txt`, `/sitemap.xml`, `/sitemap-N.xml`, `/404.html`, and the IndexNow
key file while live), self-loops, sources with a query string, targets that
are not live pages or not web addresses.
`/…/index.html` sources are allowed (Cloudflare serves pages at `/…/`). The
redirects payload therefore also depends on the site status. The frontend writes the items to
`_redirects` on every build and its `check:redirects` gate fails if a source
would hide a built page or loop. More than 2,000 items fails the build
(Cloudflare's static redirect limit).

### `GET preview?content_type=pages.standardpage&token=…`

Called by the frontend's on-demand preview route
(`/api/preview/?content_type=…&token=…`, opened by Wagtail through
wagtail-headless-preview). Returns the draft as a normal Entry, `hash`
included. A page that has never been saved previews with `id` `page:0` (and
`form.id` 0), and `first_published_at`, `last_published_at` and
`seo.sitemap.lastmod` may be null in previews.

```json
{"schema_version": 1, "entry": { /* Entry */ }}
```

### `POST forms/{page_id}/submissions`

Called only by the frontend's queue consumer, never by browsers. The Worker
has already verified Turnstile, validated the fields and sent the
notification email; the backend only stores the submission (no second email).

Headers:

- `Content-Type: application/json`
- `X-Headless-Timestamp: {unix seconds}`
- `X-Headless-Signature: sha256={hex HMAC-SHA256(FORMS_SIGNING_SECRET, timestamp + "." + raw body)}`

The backend rejects timestamps more than 300 s from its clock. Each delivery
attempt is signed afresh.

```json
{
  "submission_id": "6f1c9b0e-4d0e-4a53-9a43-1c2f1b7f0d11",
  "submitted_at": "2026-12-14T10:00:00Z",
  "data": {"your_name": "Rahim", "email": "rahim@example.com", "message": "Hello"}
}
```

Responses:

| Status | Body / error code | Consumer action |
| --- | --- | --- |
| `201` | `{"submission_id": "…", "status": "stored", "review": null}` | ack |
| `201` | same, with `"review"`: `"invalid_data"`, `"form_not_live"` or `"form_missing"` — stored with the raw data and flagged for editors to review | ack |
| `200` | `{"submission_id": "…", "status": "duplicate"}` (idempotent on `submission_id`) | ack |
| `400` | `invalid_payload`, `too_large` (malformed delivery) | send to the dead-letter queue (archived + alert) |
| `401` | `bad_signature` (bad signature or stale timestamp) | retry (clock skew or secret rotation) |
| `404` | (not returned by the current backend) | send to the dead-letter queue |
| any other status, timeout, network error | — | retry |

A correctly signed, well-formed submission is always stored, even if the
form changed or was unpublished after the visitor submitted it. NUL
characters are removed before storing. A failed insert that did not store the
submission answers `500` (retry), never "duplicate".

`data` holds every field of the form: `""` when empty, `false` for an
unchecked checkbox, `[]` for an empty multi-value field. JSON values map to
form input the way a browser would post them: lists are multiple values,
`true` is `"on"`, `false`/`null` are omitted.

## Entry

```json
{
  "id": "page:4",
  "hash": "c3d4…",
  "type": "pages.StandardPage",
  "path": "/about/",
  "locale": "en",
  "title": "About us",
  "slug": "about",
  "first_published_at": "2026-12-01T09:00:00Z",
  "last_published_at": "2026-12-10T12:30:00Z",
  "breadcrumbs": [
    {"title": "Home", "path": "/"},
    {"title": "About us", "path": "/about/"}
  ],
  "seo": { /* PageSeo */ },
  "data": { /* type-specific, see below */ }
}
```

`breadcrumbs` runs from home to the page itself, inclusive. The page's own
`hash` changes whenever anything it renders changes, including data pulled
from other objects (child listings, snippets, images, linked page paths).

### PageSeo

Resolved by the backend (wagtail-headless-seo). The frontend does not apply
fallbacks; it renders what it gets, then applies staging rules on top.

```json
{
  "title": "About us | Example Co",
  "description": "Who we are and how we work.",
  "canonical": "https://www.example.com/about/",
  "robots": {"index": true, "follow": true},
  "og": {
    "type": "website",
    "title": "About us",
    "description": "Who we are and how we work.",
    "image": null
  },
  "jsonld": [
    {"@type": "WebPage", "@id": "https://www.example.com/about/#webpage", "url": "https://www.example.com/about/", "name": "About us", "isPartOf": {"@id": "https://www.example.com/#website"}, "breadcrumb": {"@id": "https://www.example.com/about/#breadcrumb"}},
    {"@type": "BreadcrumbList", "@id": "https://www.example.com/about/#breadcrumb", "itemListElement": [
      {"@type": "ListItem", "position": 1, "name": "Home", "item": "https://www.example.com/"},
      {"@type": "ListItem", "position": 2, "name": "About us", "item": "https://www.example.com/about/"}
    ]}
  ],
  "sitemap": {"include": true, "lastmod": "2026-12-10T12:30:00Z", "images": ["/media/original_images/team.jpg"]},
  "llms": {"include": true}
}
```

- `og.image` is already resolved (page override → page's main image → site
  default) and may be null. The frontend turns it into a 1200×630 JPEG crop
  URL using the focal point.
- JSON-LD nodes may carry any schema.org properties beyond the example
  (`description`, `image`, `inLanguage`, `datePublished`, `mainEntity`, …).
  Consumers pass nodes through unchanged and validate only that each node is
  an object with `@type`.
- The frontend merges `globals.seo.jsonld` and `entry.seo.jsonld` into one
  `<script type="application/ld+json">` with a single `@graph`, escaping `<`
  so the JSON cannot close the script tag.
- `sitemap.include` and `llms.include` are false for noindex pages and for
  pages whose canonical URL points elsewhere. `sitemap.images` lists the
  images the page shows (main image first, then images in its content), not
  the social image.

### Image

Image objects are specific to where they are used: `alt` is already the final
alt text (block override, else the image's description, else `""` meaning
decorative).

```json
{
  "id": 12,
  "src": "/media/original_images/team.jpg",
  "width": 4000,
  "height": 2667,
  "alt": "The team in the studio",
  "focal_point": {"x": 0.42, "y": 0.35}
}
```

`focal_point` is the centre of the editor-chosen focal area as fractions of
width and height (0–1), or null. The frontend never downloads images; it
builds `srcset` URLs with Cloudflare image transformations
(`/cdn-cgi/image/width=…,quality=…,format=auto/media/…`), up to 2560 px wide
and never wider than `width`.

### Link

```json
{"label": "Read more", "href": "/about/", "external": false}
```

`href` is a site path for internal pages and documents (documents are
`/media/documents/…`), or an absolute `https:`, `http:`, `mailto:` or `tel:`
URL. The backend normalises what editors type (spaces and non-ASCII
percent-encoded; host names and mailto domains converted with IDNA UTS #46
non-transitional rules, as browsers do, so `ß` and `ς` are kept; no whitespace
in `tel:`; ports up to 65535)
and validates with the same rules as the frontend, so an accepted value never
fails a build. External links always carry a label. A link to a page that is
not live, or a stored link that is no longer valid, is emitted as `null` (or
left out of a list), never as a broken link. Social links (`footer.social`)
are http(s) only.

### RichText

An array of segments. HTML segments are already safe to output: internal page
links are rewritten to final paths, document links to `/media/…` paths, and
links to pages that are not live lose their `href`. Images become their own
segments so the frontend can render them responsively.

```json
[
  {"kind": "html", "html": "<p>We are a <a href=\"/about/\">small team</a>.</p>"},
  {"kind": "image", "image": { /* Image */ }, "format": "fullwidth"},
  {"kind": "html", "html": "<h2>What we do</h2><p>…</p>"}
]
```

`format` is `fullwidth`, `left` or `right`. Embeds (oEmbed) are emitted as
`html` segments; when the provider fails and no stored copy exists, an embed
with an http(s) URL becomes a plain link and anything else is dropped.

### Blocks (StreamField)

```json
{"type": "heading", "id": "0b6e…", "value": { … }}
```

| `type` | `value` |
| --- | --- |
| `heading` | `{"text": "Our work", "level": 2}` (level 2 or 3) |
| `paragraph` | `{"content": RichText}` |
| `image` | `{"image": Image, "caption": ""}` |
| `quote` | `{"text": "…", "attribution": ""}` |
| `call_to_action` | `{"heading": "…", "text": "…", "link": Link \| null}` |
| `gallery` | `{"images": [{"image": Image, "caption": ""}]}` |

The frontend fails the build on a block type it has no component for.

### Type-specific `data`

**`pages.HomePage`**

```json
{"hero": {"heading": "We design spaces", "text": "…", "image": Image | null}, "body": [Block]}
```

**`pages.StandardPage`**

```json
{"intro": "Plain-text lead paragraph or empty string", "body": [Block]}
```

**`pages.FormPage`**

```json
{
  "intro": RichText,
  "thank_you": RichText,
  "form": {
    "id": 7,
    "submit_label": "Send",
    "fields": [
      {"name": "your_name", "label": "Your name", "type": "singleline", "required": true, "help_text": "", "choices": [], "default": ""},
      {"name": "email", "label": "Email", "type": "email", "required": true, "help_text": "", "choices": [], "default": ""},
      {"name": "topic", "label": "Topic", "type": "dropdown", "required": false, "help_text": "", "choices": ["Projects", "Careers"], "default": ""},
      {"name": "message", "label": "Message", "type": "multiline", "required": true, "help_text": "", "choices": [], "default": ""}
    ],
    "notification": {"to": ["hello@example.com"], "subject": "New enquiry from the website"}
  }
}
```

- `form.id` is the page pk; the browser posts to `/api/forms/{id}/`.
- `fields` has at least one field for any form page published with the
  current backend; an empty list (older data) means no form is rendered.
- `notification.to` addresses match the HTML5 email pattern with ASCII
  (IDNA) domains and the local part exactly as entered; unusable stored
  addresses are left out (and shown to editors in the admin).
- `type` is one of Wagtail's form builder types: `singleline`, `multiline`,
  `email`, `number`, `url`, `checkbox`, `checkboxes`, `dropdown`,
  `multiselect`, `radio`, `date`, `datetime`, `hidden`.
- `notification` is used only by the Worker at runtime to send the email. It
  must never be rendered into HTML or shipped as a public asset.

**`pages.ArticleIndexPage`**

```json
{"intro": RichText, "articles": [ArticleSummary]}
```

`articles` holds every live child article, newest first.

```json
{"id": "page:21", "title": "Opening our new studio", "path": "/journal/new-studio/", "date": "2026-11-30", "excerpt": "…", "image": Image | null, "author": Person | null}
```

**`pages.ArticlePage`**

```json
{"date": "2026-11-30", "excerpt": "…", "image": Image | null, "author": Person | null, "body": [Block]}
```

### Person (snippet)

```json
{"id": 2, "name": "Nadia Rahman", "role": "Principal", "image": Image | null, "url": "https://…" | null}
```
