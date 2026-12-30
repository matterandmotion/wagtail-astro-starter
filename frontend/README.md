# Frontend: Astro on Cloudflare Workers

A static Astro site built from the Wagtail headless API (`../contract/README.md`),
plus a small Worker for what cannot be static:

| Path | What | Code |
| --- | --- | --- |
| every page | prerendered HTML, served by Workers static assets | `src/pages/[...path].astro` |
| `/media/*` | Wagtail uploads from the site's private R2 bucket | `src/lib/media.ts` |
| `/api/preview/` | Wagtail previews, rendered per request | `src/pages/api/preview.astro`, `src/lib/preview.ts` |
| `/api/forms/{id}/` | form submissions (Turnstile, validation, email, queue) | `src/pages/api/forms/[id].ts`, `src/lib/forms/` |
| queue consumers | deliver submissions to Wagtail; keep dead letters in R2 and alert | `src/lib/forms/consumer.ts` |

`src/worker.ts` is the Worker's entrypoint: it answers `/media/*` itself and
hands everything else to Astro, and it runs the queue consumers. Static files
never reach the Worker.

## Local development

Node 24 and pnpm (versions in `package.json`).

```sh
pnpm install
cp .env.example .env            # build settings: CMS_URL, CMS_BUILD_TOKEN, ...
cp .dev.vars.example .dev.vars  # Worker secrets for local runs
```

Without a backend, run the mock CMS (`pnpm mock-cms`, port 4399), set
`CMS_URL=http://127.0.0.1:4399` and `CMS_BUILD_TOKEN=mock-token` in `.env`,
and use the mock values noted in `.dev.vars.example`. The mock serves the
fixtures in `test/fixtures/`, previews for the token `preview-{page pk}`
(e.g. `/api/preview/?content_type=pages.standardpage&token=preview-4`) and
checks form deliveries like the backend.

- `pnpm dev`: Astro dev server. It syncs the content from `CMS_URL` on start
  (no separate `astro sync` needed, also on a fresh checkout). `/media/*` is
  proxied to Django at `CMS_URL` (its local file storage), so set
  `IMAGE_TRANSFORMS=off` in `.env`: there is no `/cdn-cgi/image/` locally.
- `pnpm build && pnpm preview`: the built Worker in workerd, with local
  simulations of R2, the queues and the email binding (nothing is sent).
  `/media/*` reads the local R2 bucket; put a file there with
  `npx cf r2 objects put media/original_images/photo.jpg --bucket-name <site>-media --file photo.jpg --content-type image/jpeg --local`.
- `pnpm build:mock`: the full build with every gate, against the mock CMS.

The build logs `Missing required secrets for Worker "prerender"` when the
Worker secrets are not in the build environment. It is harmless: prerendering
runs no code that uses them.

## Checks

| Command | What |
| --- | --- |
| `pnpm check` | `astro check` and `tsc` (types include the Worker's `Env`, generated from `cloudflare.config.ts` into `.cloudflare/types/`) |
| `pnpm test` | unit and integration tests (vitest) |
| `pnpm build:mock` | build plus the gates: links, redirects, assets, SEO/indexing, Worker bundle |
| `pnpm test:incremental` | proves incremental builds end to end |
| `pnpm contract:check` | validates `../contract/fixtures/` against the schemas |

## Configuration

Per-site values are at the top of `cloudflare.config.ts` (`SITE`,
`FORMS_FROM_EMAIL`, `FORMS_ALERT_EMAIL`); the rest derives from them.
`FORMS_ALERT_EMAIL` is how anyone hears of a submission the CMS could not
store: while it is empty, every build of a site with a form page warns. It
never fails the build (the submissions are still kept in R2).

**Build variables** (`.env` locally, Workers Builds variables in production):

| Variable | |
| --- | --- |
| `CMS_URL` | backend origin; also bound into the Worker as `CMS_URL`. Use the origin of the Wagtail admin: previews may be framed only by it |
| `CMS_BUILD_TOKEN` | the backend's `HEADLESS_BUILD_TOKEN` (secret) |
| `SITE_URL` | optional, Astro's `site` |
| `IMAGE_TRANSFORMS` | `on` (default) or `off` |
| `PUBLIC_TURNSTILE_SITE_KEY` | Turnstile site key for form pages |
| `CMS_TIMEOUT_MS`, `ASTRO_INCREMENTAL` | optional, see `.env.example` |

**Worker bindings** (declared in `cloudflare.config.ts`):

| Binding | Kind | |
| --- | --- | --- |
| `MEDIA` | R2 bucket `<site>-media` | Wagtail's media storage |
| `FORMS_QUEUE` | queue `<site>-forms` | submissions waiting for delivery to Wagtail |
| `FORMS_DEAD_LETTERS` | queue `<site>-forms-dlq` | submissions the backend will never accept (sent there at once) |
| `EMAIL` | send email | Cloudflare Email Service, sender `FORMS_FROM_EMAIL` only |
| `CMS_URL` | text | from the build environment |
| `FORMS_FROM_EMAIL`, `FORMS_ALERT_EMAIL`, `FORMS_DEAD_LETTER_QUEUE` | text | from the per-site block |
| `CMS_PREVIEW_TOKEN` | secret | the backend's `HEADLESS_PREVIEW_TOKEN` (previews and globals only) |
| `TURNSTILE_SECRET_KEY` | secret | Turnstile secret key |
| `FORMS_SIGNING_SECRET` | secret | the backend's `FORMS_SIGNING_SECRET` |

The Worker consumes `<site>-forms` (dead letter queue `<site>-forms-dlq`) and
`<site>-forms-dlq`.

## Runtime behaviour

### Media

`GET`/`HEAD /media/{key}` reads R2 key `media/{key}` (405 for other methods,
404 for missing objects and for keys that cannot be stored files: empty, `..`,
encoded slashes). Responses carry the object's `Content-Type`, `ETag`,
`Last-Modified`, `Content-Length`, `Accept-Ranges`,
`Cache-Control: public, max-age=31536000, immutable`, `nosniff` and a
`Content-Security-Policy` that lets no file run scripts; documents other than PDFs get
`Content-Disposition: attachment`, as Wagtail serves them. `If-None-Match` and
`If-Modified-Since` give 304, a single `Range` gives 206 (416 when outside the
file). Files up to 16 MiB are kept in the edge cache (Cache API) to save R2
reads. On hosts other than the production host of a live site, media is
`X-Robots-Tag: noindex`; the header is set on each response and never cached,
so going live takes effect at once. An R2 failure is a 503 that is not
cached.

### Previews

Wagtail's preview panel loads `/api/preview/?content_type=…&token=…`. The
Worker fetches the draft and the globals with `CMS_PREVIEW_TOKEN`, validates
them with the build's schemas and renders the page with the same templates,
with a "Preview" badge, no trackers and forms disabled. Responses are
`no-store`, `noindex` and may be framed only by `CMS_URL`'s origin (for a
local `CMS_URL` such as `http://127.0.0.1:8000`, by every loopback name of
that port, so `localhost` works too). Failures
show a short page: 400 incomplete link, 404 expired or unknown preview, 502
backend misconfigured (wrong token) or contract mismatch, 503 backend
unreachable.

### Forms

`POST /api/forms/{id}/` accepts URL-encoded, multipart (no files) and JSON
bodies up to 64 KiB. Browsers without JS get a 303 back to
`{page}#form-success` or `#form-error`; `Accept: application/json` gets JSON
(`{"ok": true}` or `{"error": {"code", "message", "fields"?}}`).

| Step | On failure |
| --- | --- |
| form id in the registry | 404 |
| honeypot (`fax-number`) filled | answers success, keeps nothing |
| Turnstile | 403 missing or rejected token; 503 Siteverify unreachable (one retry, same idempotency key); 500 without `TURNSTILE_SECRET_KEY` |
| fields valid for their Wagtail type | 400 with the field errors |
| queued on `FORMS_QUEUE` | 503, nothing sent: the visitor tries again |
| notification email (after the response) | logged as `forms.email_failed`; the submission still reaches Wagtail |

The submission is queued before the email is sent: the queue is the durable
record, and a failed email must not make the visitor resubmit and create a
duplicate. The email goes to the form's `notification.to`, with the
submitter's email as Reply-To and the values as plain text.

The queue consumer posts each submission to
`{CMS_URL}/api/headless/v1/forms/{id}/submissions`, signed afresh on every
attempt. 2xx is done (the backend stores every signed, well-formed
submission, flagging for review those whose form has changed or gone). 400
(malformed) and 404 are permanent: logged as
`forms.delivery_permanent_failure` and sent straight to the dead letter queue
through `FORMS_DEAD_LETTERS`. Anything else (401, 5xx, timeouts, the backend
down) is retried after 1, 2, 4 … minutes up to an hour, 12 retries over about
7 hours, then dead-lettered by the queue.

The dead letter consumer writes each submission to the `MEDIA` bucket under
`form-dead-letters/{date}/{submission_id}.json` (outside `media/`, so never
served), logs it in full and emails one alert per batch to
`FORMS_ALERT_EMAIL`, with the R2 keys. If the alert cannot be sent, the batch
is retried after 5, 10, 20 … minutes (capped at 12 hours, 10 retries); the
last delivery acks with `forms.dead_letter_given_up`. With no alert address
it acks once the submissions are archived. The bucket's lifecycle rule
deletes the archived copies after 30 days (`DEAD_LETTER_RETENTION_DAYS`,
quoted in the alert). The retry limits live in `cloudflare.config.ts` and
`src/lib/forms/queues.ts`, kept equal by a test.

**The form registry.** The form endpoint needs each form's fields, recipients
and page path, which must never be public. The pages loader writes them to
`src/generated/forms.json` on every content sync, from the whole content store
(complete after any sync, incremental or not), and only the form endpoint
imports it. The Worker bundle is rebuilt on every build, so it always has the
current forms, while prerendered pages do not depend on the registry and are
not re-rendered when it changes (`pnpm test:incremental`, step 3b). The
globals loader writes `src/generated/site.json` the same way (the indexable
host, for media); until a first sync writes it, the Worker treats every host
as not indexable. `src/generated/` is ignored by git.

### Builds

`pnpm build` (`scripts/build.mjs`) decides between a full and an incremental
build, runs the gates and keeps the previous output when anything fails (see
`../docs/ARCHITECTURE.md#the-build`). An incremental `astro build` that
exits with an error after every loader's content sync completed is retried
once with `astro build --force`; a failed content sync, a failed gate or a
stopped build is not retried. The gates: `check:links`, `check:redirects`
(no `_redirects` rule may hide a built page or file, except an old
`…/index.html` address, or loop; one hiding a `public/` file only warns),
`check:assets`, `check:seo`, `check:bundle`.

`check:seo` reads the site status from the content sync record, never from
the output it checks. Every page needs one title, description, canonical,
robots meta and JSON-LD graph, and there must be a `robots.txt`. In staging
it fails an indexable page, a host without `X-Robots-Tag: noindex`, a tracker
(its host, the tracking component or an id set in the CMS), a verification
meta (Google, Bing, Facebook), a `Sitemap:` line in `robots.txt`, an IndexNow
key in the globals and any IndexNow key file in the output. On a live site it
fails when every page is noindex, when the production host gets
`X-Robots-Tag: noindex` or another host does not, and when `robots.txt` lacks
its `Sitemap:` line.

### Indexing on other hosts

`_headers` sends `X-Robots-Tag: noindex` on every host and removes it on the
production host of a live site (`site.production_url`, which must be https
without a port for the host rule; otherwise a live site gets no
`X-Robots-Tag`). A wrong production URL in the CMS therefore noindexes the
live site; `check:seo` verifies the effective headers for the production host
and for other hosts on every build.

## Per-site setup on Cloudflare

1. Edit the per-site block in `cloudflare.config.ts`.
2. Create the bucket and queues before the first deploy:
   `npx cf r2 buckets create --name <site>-media`,
   `npx cf queues create --queue-name <site>-forms`,
   `npx cf queues create --queue-name <site>-forms-dlq`.
3. Onboard the sending domain to Cloudflare Email Service. Recipients outside
   your verified addresses need a paid Workers plan.
4. Set the Worker secrets, e.g.
   `npx cf workers secrets update TURNSTILE_SECRET_KEY --worker <site> --type secret_text --text …`
   for `CMS_PREVIEW_TOKEN`, `TURNSTILE_SECRET_KEY` and `FORMS_SIGNING_SECRET`.
5. Attach the custom domain (`workersDev` and preview URLs are off).
6. In the backend: `FRONTEND_URL` is this site (previews open
   `{FRONTEND_URL}/api/preview/`), and `FORMS_SIGNING_SECRET` matches the
   Worker's.

**Workers Builds:** root directory `frontend`, build command `pnpm run build`,
deploy command `npx cf deploy --prebuilt`, build cache on (it keeps
`node_modules/.astro`, where incremental builds keep their state), and the
build variables above.
