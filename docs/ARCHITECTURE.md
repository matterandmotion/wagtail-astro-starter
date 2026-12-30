# Architecture

How a site built from this starter works, end to end. The API shapes are in
[contract/README.md](../contract/README.md); the reasons behind the choices
are in [DECISIONS.md](DECISIONS.md).

## Components

| Part | Runs on | Does |
| --- | --- | --- |
| Wagtail backend (`backend/`) | shared VPS: systemd, uv, Nginx, PostgreSQL 18 | admin, headless API, snapshots, build triggers, form storage |
| Task worker | same VPS, alongside the backend | snapshot updates, build triggers and build checks (django-tasks) |
| `tick` timer | same VPS, every 5 minutes | scheduled publishing, tasks due while the backend sleeps, unfollowed build checks |
| Workers Builds | Cloudflare | runs `pnpm run build` in `frontend/`, deploys the result |
| Site Worker (`frontend/`) | Cloudflare Workers with static assets | serves the static site, `/media/*`, previews, form posts, queue consumers |
| R2 bucket | Cloudflare | Wagtail uploads (private; read by the Worker only) |
| Queue + dead-letter queue | Cloudflare | form submissions on their way to Wagtail |

One backend serves one site (the default Wagtail site). Each site has its own
repository, backend, database, Worker, bucket and queues.

## From publish to visitor

1. An editor publishes a page. In the same database transaction, signal
   handlers mark the affected snapshot keys dirty.
2. After commit, a task regenerates the dirty snapshots ("drain"). If any
   snapshot really changed, a deployment is scheduled
   `BUILD_DEBOUNCE_SECONDS` (60) later; further changes join it.
3. When the delay is up, a task drains once more, records which page paths
   changed, and POSTs the Worker's Workers Builds deploy hook.
4. Workers Builds runs the build wrapper. It fetches the manifest, decides
   between a full and an incremental build, and runs `astro build`. The
   content loader fetches only entries whose hash changed; Astro re-renders
   only pages whose `cacheKey` changed. Post-build gates check the output.
5. Workers Builds deploys the output (`npx cf deploy --prebuilt`).
6. A task checks the build's status every minute. When it succeeds on a live
   site, the changed URLs are submitted to IndexNow.
7. Visitors get static HTML from Workers static assets. The Worker only runs
   for `/media/*`, `/api/preview/`, `/api/forms/{id}/` and unknown paths.

## Headless API and snapshots

The backend has its own small API under `/api/headless/v1/` (bearer token,
JSON, `Cache-Control: no-store`):

| Endpoint | Used by | Notes |
| --- | --- | --- |
| `GET manifest` | build | id, hash, path and type of every routable page; `full_rebuild_token`; globals and redirects hashes (validated, not used: the build fetches both every time) |
| `GET entries?ids=` | build | up to 100 entries per request, from snapshots |
| `GET globals` | build, preview | site status, SEO, tracking, navigation, footer, image quality |
| `GET redirects` | build | Wagtail redirects, written to `_redirects` |
| `GET preview` | Worker | a draft, serialized on the fly |
| `POST forms/{id}/submissions` | queue consumer | HMAC-signed, no bearer token |

The build uses `HEADLESS_BUILD_TOKEN`. The Worker holds only
`HEADLESS_PREVIEW_TOKEN` (as its `CMS_PREVIEW_TOKEN` secret), which the
preview and globals endpoints accept and nothing else does.

### Snapshots

Every routable page (live, public, under the site root, a starter page type)
has a `Snapshot` row holding its serialized entry and hash, keyed `page:{pk}`.
`globals` and `redirects` have one row each. The manifest and `entries` are
read from these rows, so they cost the same however large the site is.
An entry holds everything the page renders except globals: rich text with
internal links already resolved to paths, images as `/media/` paths with
dimensions and focal point, child listings, authors, breadcrumbs and resolved
SEO data.

### Dirty keys

Handlers in `headless/signals.py` mark keys dirty (`DirtyKey` rows) in the
same transaction as the change:

| Change | Marks |
| --- | --- |
| a page saved (publish, unpublish, move, slug change, scheduled publish, bulk actions) | that page |
| a page deleted | that page and everything referencing it |
| an image, document or snippet saved or deleted | every page and setting that references it (Wagtail's reference index, followed through snippets) |
| navigation, footer, tracking or image settings | `globals` |
| Search & social or Site status settings | every entry and `globals` (titles, canonical URLs and default images use them) |
| Organization or AI & crawlers settings | `globals` |
| a Wagtail redirect | `redirects` |
| a page view restriction | the page and its descendants |
| the Wagtail `Site` | everything |

Saving a draft marks the page too, but its snapshot is built from the live
version and does not change, so it never triggers a build. Wagtail's
reference index records only live content, so drafts never cause
invalidations either. Settings models are registered with the reference index
at start-up, so a page or image used in a menu reaches `globals`. Wagtail
updates the reference index in a background task, so a reference added by a
publish is known once that task has run (seconds, or the next `tick` if the
backend went to sleep); the nightly verification covers the gap.

### Drain

`drain()` processes dirty keys until none are left. For each key it
re-serializes, compares the hash with the stored snapshot and saves it if it
changed. A real change fans out:

- to entries that declared they embed this one (an article's index page,
  through `PageSerializer.embedded_in()`);
- when a page's path, title or liveness changed: to its descendants
  (breadcrumbs), to everything that references it (links, menus) and to
  `redirects`.

The paths of entries that were added, changed or removed are recorded in the
same transaction (`ChangedPath`) for IndexNow. Every transaction that writes
dirty keys first locks one row (`HeadlessState`), so only one drain runs at a
time and an older snapshot can never overwrite a newer one. A key marked
again while it is processed keeps a new token and is processed once more.

**The manifest drains before answering**, so it is never older than the
content, even if the task worker lags or the backend has just woken up.

### Verification

- `verify_snapshots` runs nightly (the `verify` timer, one site at a time
  under a host-wide lock shared with the database backup). It re-serializes
  everything, repairs any snapshot that drifted, logs the keys and schedules
  a build. Drift means an invalidation rule missed a dependency.
- `rebuild_snapshots` runs on every deploy, so new serializer code reaches
  the snapshots; it schedules a build only if output changed.
- `full_rebuild_token` is `SERIALIZER_VERSION:counter`. The counter goes up
  when an editor clicks **Full rebuild** and when the site goes live or back
  to staging; `SERIALIZER_VERSION` is bumped in code when output changes for
  unchanged content.

### Build triggers and deployments

`headless/builds.py` keeps one `Deployment` row per build request, shown on
the admin's **Deployments** page:

- at most one deployment is *scheduled* at a time (a database constraint);
  changes during the debounce join it. **Rebuild now** skips the delay;
  **Full rebuild** also bumps the counter;
- the trigger task drains, takes the recorded changed paths and calls the
  deploy hook. Cloudflare merges calls while a build is still queued
  (`already_exists`), shown as "Merged into a queued build". A failed call
  (Cloudflare's rate limit, a network error) is retried after 1, 5 and 15
  minutes ("Waiting to retry"); only then does the deployment end as "Could
  not trigger";
- without `CLOUDFLARE_DEPLOY_HOOK_URL` the deployment is recorded as
  *skipped* (normal locally);
- a `sync_deployment` task checks the build every 60 seconds for up to 45
  minutes, using `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` (Workers
  CI Read). The `tick` timer checks builds no task is following. Without
  those credentials the Deployments page and the dashboard say the status is
  unknown and why, and going live is refused;
- when the latest deployment with an outcome failed ("Failed" or "Could not
  trigger"), every editor's dashboard says the website was not updated;
- on success, the changed paths of this and every earlier unannounced
  deployment are submitted to IndexNow (live sites only). A failed
  submission is logged and never retried: search engines find the change on
  their next crawl.

### Idle backends

Nginx connects to a systemd socket. The first connection starts a
`systemd-socket-proxyd`, which starts gunicorn and the task worker; after
`IDLE_TIMEOUT` (15 minutes) without connections the proxy exits and the
backend and worker stop. Cold starts take a little over a second. Tasks
queued while the backend sleeps (for example by scheduled publishing) run in
the next `tick`. See [ops/README.md](../ops/README.md).

## The build

Workers Builds runs `pnpm run build` in `frontend/`, which is
`scripts/build.mjs`:

1. Fetch the manifest. No manifest, no build.
2. Decide the mode. A **full** build (`astro build --force`) runs when any of
   these hold, otherwise an **incremental** one:
   - there is no Astro incremental cache or no record of a previous
     successful build (first build, cache expired, or the last build failed);
   - the record was written by another version of the wrapper (its
     `STATE_VERSION`);
   - an input Astro does not track changed: `astro.config.*`,
     `cloudflare.config.*`, middleware, integrations,
     `src/content.config.*`, `src/lib/cms/**`, the wrapper itself
     (`scripts/build.mjs`, `scripts/lib/**`), `SITE_URL`,
     `IMAGE_TRANSFORMS`, any `PUBLIC_*` variable, or the Node major version
     (`scripts/lib/fingerprint.mjs`);
   - the manifest's `full_rebuild_token` differs from the last good build's;
   - the last full build is 7 days old or more;
   - `ASTRO_INCREMENTAL=0` is set (the kill switch).
   The reasons are printed at the top of the build log.
3. Delete the build record and move the previous output aside.
4. Run `astro build`. The content loaders run first (below).
5. Run the gates. If an incremental `astro build` exits with an error after
   every loader's content sync completed, run `astro build --force` and the
   gates once more: a stale cache or an Astro bug is then out of the way. A
   failure before the sync completed (the CMS unreachable, an invalid entry)
   or a failed gate would fail a full build the same way and is not retried,
   nor is a build stopped by a signal. An error thrown while rendering (a
   reserved path, more than 2,000 redirects, a block without a component)
   cannot be told apart from a cache problem, so it is retried, and fails
   again.
6. If it still fails, delete the new output, put the previous output back
   and exit non-zero. Because the record was deleted, the next build is a
   full one.
7. On success, write the record (fingerprint, token, dates).

Before step 3, a site with a form page and an empty `FORMS_ALERT_EMAIL` (in
`cloudflare.config.ts`) gets a warning in every build log: that address is
how anyone learns of a submission the CMS could not store (it is still kept
in R2). It never fails the build, since editors publishing a form cannot set
it.

### Content sync

`src/content.config.ts` defines three collections, filled by the loaders in
`src/lib/cms/loader.ts`:

- **pages**: fetch the manifest, check it (count equals entries, no zero
  entries, no duplicate ids or paths), compare each row's hash with the
  stored entry's digest, fetch the changed ids in batches of 100 (4 at a
  time), validate each entry with zod and check that it matches its manifest
  row. Only when everything has been fetched and validated is the store
  changed: changed entries set, removed entries deleted. Then the store must
  hold exactly `count` entries with the manifest's hashes. If the entry
  schema changed since the last sync, every entry is refetched. The loader
  also writes the form registry (`src/generated/forms.json`).
- **globals** and **redirects**: one entry each, digest = backend hash. The
  globals loader writes the indexable host (`src/generated/site.json`).

The API client throws on any non-2xx response, timeout (30 s per attempt by
default, `CMS_TIMEOUT_MS`), malformed JSON, unknown `schema_version` or zod
failure. Network errors, timeouts and 5xx responses are retried with
backoff, 4 attempts in all, which also covers waking an idle backend.

`astro build --force` also clears Astro's content data store, so a full build
refetches every entry.

### Routes and cacheKey

Every CMS page, the home page included, comes from one route,
`src/pages/[...path].astro`. Its `getStaticPaths` returns each page with

```
cacheKey = entry hash + ":" + globals hash
```

so a page re-renders when its own content or anything site-wide changes, and
is copied from the cache otherwise. A page's template comes from
`src/templates/PageTemplate.astro` and its blocks from
`src/components/Blocks.astro`; an unknown page type or block fails the build.
Paths under `/api/`, `/media/`, `/cdn-cgi/`, `/404/`, `/500/` or starting with
`_` fail the build (the backend refuses those slugs too).

Files without a `cacheKey` are rendered on every build: `sitemap.xml` and its
chunks, `robots.txt`, `llms.txt`, the 404 page, `_headers`, `_redirects` and
the IndexNow key file.

### Gates

Run by the wrapper after `astro build`; each can be run alone with
`pnpm check:<name>`.

| Gate | Fails when |
| --- | --- |
| `check:links` | an internal link points at no page, file or redirect |
| `check:redirects` | a `_redirects` rule's source is a built page or file (Cloudflare would redirect before serving it), a rule redirects to itself, or a line is not `from to status`. Allowed: an old `…/index.html` address (Cloudflare serves pages at `…/`) and, with a warning, a file from `public/` |
| `check:assets` | a page references an `/_astro/` file that is not in the output (a cached page pointing at an old bundle) |
| `check:seo` | a page lacks exactly one title, description, canonical, robots meta or JSON-LD graph; there is no robots.txt; in staging, a page is indexable, loads a tracker (a tracker host, the tracking component, or a tracker id set in the CMS) or has a Google, Bing or Facebook verification meta, robots.txt has a `Sitemap:` line, the globals carry an IndexNow key or the output has a key file; on a live site, every page is noindex or robots.txt has no `Sitemap:` line; `_headers` gives the wrong `X-Robots-Tag` for the production host or for other hosts |
| `check:bundle` | the Worker code contains content data (an on-demand route imported the content store) or is over 1 MiB gzipped |

The site status the gates check against comes from the sync record, never
from the output being checked.

### Cache and output

Astro keeps its incremental cache and content data store in
`node_modules/.astro`; the wrapper keeps its build record and the sync
facts for the gates there too. Workers Builds' build cache keeps
`node_modules/.astro` between builds (it must be enabled for the Worker).
Cloudflare purges it 7 days after it was last read, the same period as the
wrapper's full-build rule; an expired or cleared cache simply means a full
build. The output goes to
`.cloudflare/output/v1/workers/default/{assets,bundle}`, which
`npx cf deploy --prebuilt` uploads.

## Media and responsive images

**Storage.** In production Wagtail stores uploads in the site's private R2
bucket through django-storages, under `media/`, so the object key equals the
URL path without its leading slash (`/media/original_images/a.jpg` is key
`media/original_images/a.jpg`). Names are never reused (`file_overwrite` off)
and objects carry `Cache-Control: public, max-age=31536000, immutable`. The
storage's custom domain is the host of `FRONTEND_URL`, so image and document
links in the admin also go through the site's Worker. Locally, files stay on
disk and `astro dev` proxies `/media/` to Django.

**Serving.** `src/worker.ts` answers `/media/*` before Astro: it reads the
object through the `MEDIA` binding, answers conditional (304) and single
range (206) requests, keeps files up to 16 MiB in the edge cache, sends
documents other than PDFs as downloads, forbids scripts in served files and
adds `X-Robots-Tag: noindex` on every host except the production host of a
live site. That header is added per request and never cached, so going live
takes effect at once. A missing object is a 404; an R2 error is an uncached
503.

**Images.** Payloads carry the original's path, width, height, alt text and
focal point. `CmsImage` writes `srcset` URLs on Cloudflare image
transformations:

```
/cdn-cgi/image/width=W,quality=Q,format=auto[,fit=cover,height=H,gravity=(x=X,y=Y)]/media/...
```

- fluid images: widths from 320 to 2560 px, never wider than the original,
  with `sizes` multiplied by 1.25 so images stay crisp;
- fixed-size images: 1x, 2x and 3x density candidates, leaving out those
  wider than the original;
- crops (`aspectRatio`) centre on the editor's focal point;
- social images: a 1200×630 JPEG crop;
- quality from **Settings › Images** (default 85).

Cloudflare transforms each URL on its first request and caches the result.
The build writes URLs only; it never downloads a file. With
`IMAGE_TRANSFORMS=off` (local development) plain `/media/` URLs are used.

Originals are at most 2560 × 2560 pixels, the widest the frontend shows: the
admin's image form (`core/images.py`) refuses larger uploads, reading the size
from the file header so huge scans are never decoded, and its messages link
to `IMAGE_RESIZE_TOOL_URL`. Images created in code (demo content, tests)
bypass the form.

## Previews

Wagtail's preview panel (wagtail-headless-preview) loads
`{FRONTEND_URL}/api/preview/?content_type=…&token=…` in an iframe. That route
runs in the Worker on each request: it fetches the draft and the globals with
`CMS_PREVIEW_TOKEN`, validates them with the build's schemas and renders the
same templates with a "Preview" badge, no trackers and forms disabled.
Responses are `no-store`, `noindex` and may be framed only by `CMS_URL`'s
origin; a local `CMS_URL` (`localhost`, `127.0.0.1` or `[::1]`) allows all
three names for its port, so the admin may be opened on any of them. Failures render a short page: 400 for an incomplete link, 404 for an
expired preview, 500 when `CMS_URL` or `CMS_PREVIEW_TOKEN` is not set, 502
for a token or contract problem, 503 when the backend is unreachable. The
route never imports the content store.

## Forms

Forms use Wagtail's form builder for field definitions and submission
storage. The page payload carries the fields and the notification
recipients; the pages loader writes them to `src/generated/forms.json`,
which only the Worker's form endpoint imports (recipients never appear in
public files).

`POST /api/forms/{id}/` (URL-encoded, multipart without files, or JSON, up to
64 KiB):

| Step | On failure |
| --- | --- |
| look up the form in the registry | 404 |
| read the body | 413 over 64 KiB, 415 another content type, 400 an unreadable body (`invalid_payload`) or a file (`files_not_supported`) |
| honeypot field filled | answers success, keeps nothing |
| Turnstile Siteverify | 403 rejected, 503 Siteverify unreachable |
| validate every field by its Wagtail type | 400 with field errors |
| send to `FORMS_QUEUE` | 413 if the submission is too large for a message; 503, nothing sent: the visitor tries again |
| notification email via Cloudflare Email Service, after responding | logged (`forms.email_failed`); the submission still reaches Wagtail |

Browsers without JavaScript get a 303 back to the page (`#form-success` or
`#form-error`); the enhanced form gets JSON. Turnstile needs JavaScript,
though, so without it the spam check always fails and the visitor lands on
`#form-error`. On success the page fires `generate_lead` (GA4, GTM) and
`Lead` (Meta Pixel) when those trackers run. The queue is the durable
record, so a failed email never makes a visitor resubmit. The mailer sits
behind a small interface (`src/lib/forms/mailer.ts`) so another provider
can replace Email Service.

The queue consumer posts each submission to
`/api/headless/v1/forms/{id}/submissions`, signed with
`FORMS_SIGNING_SECRET` (HMAC-SHA256 over timestamp and body, signed afresh on
each attempt):

- 2xx: done (201 stored, 200 duplicate: delivery is idempotent on
  `submission_id`);
- 400 (a malformed or oversized payload) or 404 (a wrong `CMS_URL`): the
  backend will never accept it; the submission goes straight to the
  dead-letter queue;
- anything else (401 after a secret rotation or clock skew, 5xx, timeout,
  backend asleep or deploying): retried after 1, 2, 4 … minutes, capped at
  an hour, 12 retries over about 7 hours, then moved to the dead-letter
  queue.

The dead-letter consumer keeps each submission in the site's R2 bucket
(`form-dead-letters/{date}/{submission_id}.json`, outside `media/`, so never
served), logs it in full and emails one alert per batch to
`FORMS_ALERT_EMAIL`. A failed alert is retried with a growing delay for about
two days; only the queue's last delivery gives up, and the submission is
still in R2 and the logs. An R2 lifecycle rule deletes the archived copies
after 30 days.

The backend checks the signature and a 300-second clock window, validates the
data with the page's own form and stores a normal Wagtail form submission. It
never sends email. The visitor was told the submission worked, so a signed,
well-formed submission is always stored: if the form has changed, been
unpublished or been deleted since the build, it is stored with the data as
received and listed under **Reports › Form submissions to review** (and on
the dashboard) until someone marks it reviewed, which deletes that copy of
the data. Only a bad signature (401) or a malformed or oversized payload
(400) is refused. NUL characters are refused by the Worker (as Django's forms
do) and dropped by the backend, since PostgreSQL cannot store them.

## Staging and go-live

The site status lives in **Settings › Site status** (wagtail-headless-seo)
and changes only through **Settings › Go-live checklist**.

| | Staging | Live |
| --- | --- | --- |
| robots meta | `noindex, nofollow` on every page | each page's own setting |
| `X-Robots-Tag` (`_headers`, media) | `noindex, nofollow` on static files and `noindex` on media, on every host | none on the production host, the same as in staging on every other host |
| robots.txt | allows crawling, no `Sitemap:` line | crawler and AI rules, `Sitemap:` line |
| GA4, GTM, Meta Pixel, verification tags | never rendered | rendered if set |
| IndexNow | no key, no submissions | key file served, changed URLs submitted after each successful deploy |
| admin | staging banner on every page | no banner |

Crawling stays allowed in staging so crawlers can see the noindex. Because
paths are site-relative and only absolute URLs (canonical, JSON-LD, sitemap)
use the production URL, the same build serves the staging host and the
production host.

**Go live** requires every required check to pass (production URL set,
deploy hook configured, build results tracked, plus any checks a site adds). It sets the status,
generates the IndexNow key, marks every snapshot dirty, records every page
path for IndexNow and requests a full rebuild. Once that build succeeds,
every URL is submitted. **Return to staging** does the same in reverse
(without IndexNow). Steps for operators: [DEPLOYMENT.md](DEPLOYMENT.md#go-live).

## Failure modes

| Situation | What happens |
| --- | --- |
| Backend asleep when a build starts | The manifest request wakes it (about a second); the client allows 30 s per attempt and retries. |
| Backend down or unreachable during a build | Requests fail after 4 attempts, the build fails, the previous deployment stays live, the next build is a full one. Publishing again (or **Rebuild now**) once the backend is back triggers a new build. |
| Wrong token, unknown `schema_version`, malformed JSON, zod failure | The build fails at once with the endpoint and the reason; the live site is unchanged. |
| A page or setting cannot be serialized (a serializer raises) | Every drain stops at that key, so the manifest answers 500 and every build fails until it is fixed. The error is kept on the key's dirty row, and the dashboard and the Deployments page show "The website is not being updated" with the page and the error. It clears by itself once the key serializes or is no longer needed (see RUNBOOKS.md, "Content cannot be prepared"). |
| Manifest count mismatch, zero pages, duplicate paths | The build fails before the content store is touched. |
| A page unpublished or edited while the build syncs | The entry is reported missing or its hash differs from the manifest: the build fails, and the change has already queued another build. |
| More than 2,000 redirects | The build fails (Cloudflare's limit for static redirects). |
| An incremental `astro build` fails after the content synced | Retried once as a full build in the same run; if that fails too, as below. |
| A gate fails | The previous output is restored, the build fails, the next build is a full one. Editors see "The website was not updated" on the dashboard, unless a push to the repository started the build (it has no deployment in the admin; only Cloudflare shows it). |
| Deploy hook call fails | Retried after 1, 5 and 15 minutes; then the deployment shows "Could not trigger" and every editor's dashboard says so. **Rebuild now** tries again. A newer deployment triggered meanwhile replaces one waiting to retry ("Included in a newer deployment"). |
| Build status cannot be fetched | The deployment stays pending and is checked again; without API credentials outcomes are never shown (the admin says so) and IndexNow is never sent. |
| A Wagtail redirect's source is a live page or an address the website serves (robots.txt, sitemaps, llms.txt, the 404 page, the IndexNow key file, `/api/`, `/media/`, `/_…`), or it loops | Left out of `_redirects` (a page wins, as in Wagtail) and listed on the Deployments page; `check:redirects` fails the build if one gets through. |
| A form changed, was unpublished or was deleted after a visitor submitted | The submission is stored anyway, flagged for review in the admin. Its copy of the data is deleted once reviewed or when the Wagtail submission is deleted. |
| A form's stored notification address cannot be used | Left out of the notification; every editor's dashboard lists it until it is corrected. |
| Snapshot invalidation missed a dependency | The nightly verification repairs it, logs a warning and triggers a build. |
| Queue backlog (backend down for hours) | Visitors are unaffected; submissions wait and retry for about 7 hours, then go to the dead-letter queue: kept in R2, logged, and an alert email (retried for about 2 days). Notification emails were already sent. |
| Queue unavailable when a visitor submits | 503; the visitor is asked to try again, nothing is half-sent. |
| Email Service fails | Logged; the submission still reaches Wagtail. |
| Turnstile unreachable | 503 for that submission (one retry first). |
| R2 object missing | `/media/...` returns 404 and image transformation URLs for that file fail too. The build is unaffected (it never reads media). |
| R2 unavailable | `/media/...` returns an uncached 503. |
| IndexNow submission fails | Logged; not retried. |
| Workers Builds limit (20 minutes) exceeded | The build fails like any other; see [RUNBOOKS.md](RUNBOOKS.md#build-failing). |
