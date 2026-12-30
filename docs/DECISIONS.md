# Decisions

Short records of the significant choices, accepted in December 2026. Each
has the context, the decision, its consequences and the alternatives that
were rejected. When a decision changes, edit its entry and say why.

## 1. Cloudflare Workers, not Pages

**Context.** The frontend is static, but media, previews and form posts need
code at the edge, plus queue consumers. Cloudflare recommends Workers with
static assets for new projects; Pages is feature-frozen (not deprecated).

**Decision.** One Worker per site: static assets for the pages, a custom
entrypoint (`src/worker.ts`) for `/media/*` and the queue consumers, Astro's
handler for previews and forms. Built and deployed by Workers Builds.

**Consequences.** Static files never invoke the Worker. Configuration lives
in `cloudflare.config.ts` (the `cf` CLI used by `@astrojs/cloudflare` 15).
Workers Builds limits apply (20 minutes per build).

**Rejected.** Pages: frozen, and Functions would still be needed. Serving the
frontend from the VPS: it would put visitor traffic on the shared box.

## 2. Own headless API instead of Wagtail API v2

**Context.** Builds need a cheap manifest of page hashes and complete,
denormalized page payloads. Wagtail API v2 serves rich text in database
format, has no snippets endpoint, returns at most 20 items per request by
default (`WAGTAILAPI_LIMIT_MAX`), and is deprecated
in Wagtail 8.2 (removal in 9.0). API v3 is a preview and not in 7.4 LTS.

**Decision.** A small JSON API under `/api/headless/v1/` defined by
`contract/README.md`, with fixtures written by a backend command and validated
by the frontend's zod schemas in CI. Models still declare `api_fields`, so a
later move to API v3 stays open.

**Consequences.** The starter owns its serializers and their tests. Contract
changes follow the additive, backend-first rules and `schema_version`.

**Rejected.** API v2 (above). GraphQL (wagtail-grapple): another dependency
that must follow every LTS, and no manifest or hashes.

## 3. Publish-time snapshots

**Context.** An incremental build needs to know cheaply which pages changed,
including changes that come from other objects (an image's focal point, an
author's name, a linked page's new path, a menu).

**Decision.** Store each entry's serialized JSON and hash when content
changes: signals mark keys dirty in the same transaction, a task drains them
and fans out along dependencies, the manifest drains before answering, a
nightly job re-serializes everything and repairs drift.

**Consequences.** The manifest is a single query; `entries` is a lookup.
Invalidation rules must cover every dependency a payload has (the nightly
check catches misses). The database holds a second, serialized copy of the
live content.

**Rejected.** Serializing on request: the manifest would cost a full
serialization of the site. Diffing by `last_published_at`: misses changes to
images, snippets, settings and linked pages.

## 4. One catch-all route with a cacheKey

**Context.** Astro's incremental builds skip only paths returned by
`getStaticPaths` with a `cacheKey`, and only while the route's code is
unchanged.

**Decision.** Every CMS page comes from `src/pages/[...path].astro` with
`cacheKey = entry hash + ":" + globals hash`; templates are chosen by page
type from a registry. Paths come from the backend.

**Consequences.** A content change re-renders only the pages whose hash
changed; a change to globals re-renders every page. A code change to any
template re-renders every page, which is acceptable because code changes
are rare and the wrapper also runs full builds. Adding a page type needs no
new route.

**Rejected.** A route per page type: more files and `getStaticPaths` copies,
and a home page special case, for little gain.

## 5. Cloudflare image transformations, not build-time images

**Context.** Processing images during the build makes builds slow and
defeats incremental builds; media libraries are large and visual sites need
crisp images.

**Decision.** Astro's image service is `passthrough`. `CmsImage` writes
`srcset` URLs on `/cdn-cgi/image/...` (widths up to 2560 px, `sizes` × 1.25,
focal-point crops, quality from a site setting). The build never downloads
media.

**Consequences.** Cloudflare bills unique transformations above the monthly
free allowance. The first request for each size is slower. Images must be on
the same zone as the page, which `/media/` on the site domain guarantees.

**Rejected.** Astro's image processing at build time. Wagtail renditions:
generating them would load the shared VPS and need warming. A separate
image product with its own uploads.

## 6. Media on the site's domain, served by its Worker

**Context.** Uploads go to a private R2 bucket. Image transformations need
the source on the same zone, and a separate media hostname per site adds DNS
and certificates.

**Decision.** The site Worker serves `/media/*` from its R2 binding, with
range and conditional requests and edge caching. The backend's storage uses
the frontend host as its custom domain, so admin links work the same way.

**Consequences.** One hostname per site for everything. Media works on the
staging host and the production host alike. Admin thumbnails depend on the
Worker being deployed. Media responses are noindex on every host in
staging, and on every host but the production host once live.

**Rejected.** A public bucket on a custom domain (another hostname, a public
bucket). A separate media Worker (one more deployment per site). Serving
media from the VPS (every image would wake the backend).

## 7. A standalone pnpm project for the frontend

**Context.** Workers Builds runs in a root directory and caches
`node_modules/.astro` and the pnpm store; a workspace at the repository root
would move `node_modules` away from the project.

**Decision.** `frontend/` is its own pnpm project (its own lockfile and
`pnpm-workspace.yaml`, used only for build approvals and dependency
overrides). Workers Builds uses `frontend` as its root directory.

**Consequences.** No `package.json` at the repository root; frontend commands
run from `frontend/`.

**Rejected.** A root pnpm workspace: no second JavaScript package needs it,
and it complicates the build root and cache.

## 8. systemd and uv, not Docker

**Context.** Thirty to fifty small backends on one VPS, run by a team that
already operates systemd and Nginx; backends must use little memory and stop
when idle.

**Decision.** Native systemd units per site, rendered from the site
repository at deploy time and validated by a root helper; Python from uv,
installed once per host; one release directory per commit with an atomic
switch and automatic rollback.

**Consequences.** The host kit targets Ubuntu (distribution specifics in
one file). No image registry or container runtime. Site isolation comes from
Linux users and systemd sandboxing.

**Rejected.** Docker or Compose: memory per container, harder idle stop, image
builds and a registry. A managed platform per site: cost at this scale.

## 9. Idle stop through socket activation

**Context.** Most sites are edited rarely; a running backend uses about
250 MB.

**Decision.** Nginx talks to a systemd socket; the first connection starts
`systemd-socket-proxyd`, which pulls in gunicorn and the task worker and exits
after 15 idle minutes, taking them down. Periodic work runs in one `tick`
timer every 5 minutes.

**Consequences.** The first request after a pause takes about a second
longer. While a backend sleeps, queued tasks and scheduled publishing wait
for the next tick (up to 5 minutes). Builds and form deliveries allow for
the wake-up with generous timeouts and retries.

**Rejected.** Always-on backends (memory). A shared multi-site Django
process (couples sites and their upgrades).

## 10. Shared PostgreSQL with peer authentication

**Context.** Every site needs a real database; running a cluster per site
wastes memory.

**Decision.** One PostgreSQL 18 cluster on the host, listening only on its
unix socket. Each site has a role and database with its Linux user's name
and connects by peer authentication.

**Consequences.** No database passwords to manage; a site can reach only its
own database. Cluster upgrades and restarts affect every site and are done
by hand. Connections are limited per role.

**Rejected.** A cluster per site (memory). SQLite in production (web and
worker write concurrently; backups). Password authentication over TCP.

## 11. Forms through the Worker and a queue (option A)

**Context.** Backends sleep, visitors must not wait for one to start, and
editors expect submissions in Wagtail.

**Decision.** Wagtail's form builder defines fields and stores submissions.
The Worker checks the honeypot and Turnstile, validates by field type, puts
the submission on a Cloudflare Queue and sends the notification email; a
queue consumer delivers it to a signed backend endpoint, with retries, a
dead-letter queue and an alert.

**Consequences.** Visitors never depend on the backend. Fields are validated
twice (Worker, then the page's Django form); a submission to a form changed
between submit and delivery is still stored, with the data as received, and
flagged for editors to review. The Worker and the backend share a signing
secret (`FORMS_SIGNING_SECRET`).

**Rejected.** Option B, posting to the backend directly: visitors wait for
cold starts and the backend would need an email provider. Third-party form
services: data outside the CMS.

## 12. Cloudflare Email Service behind a swappable mailer

**Context.** No email provider has been chosen for the backend.

**Decision.** The Worker sends form notifications and dead-letter alerts
through Cloudflare Email Service (`send_email` binding), behind the `Mailer`
interface in `src/lib/forms/mailer.ts`. The backend sends no email; password
reset by email is disabled.

**Consequences.** The sender domain must be onboarded to Email Service.
Replacing the provider means implementing `Mailer`. Superusers reset
passwords in the admin.

**Rejected.** SMTP from the backend (no provider; it may be asleep). A
transactional email service now (another account per site, for no gain yet).

## 13. SEO as a separate package

**Context.** SEO, GEO and AEO features (fields, settings, JSON-LD,
robots.txt, IndexNow, go-live checklist) are useful beyond this starter and
must work on every Wagtail LTS.

**Decision.** `wagtail-headless-seo` is a self-contained Wagtail app in its
own repository ([matterandmotion/wagtail-headless-seo](https://github.com/matterandmotion/wagtail-headless-seo)), with its
own tests and CI matrix (every Wagtail LTS and the latest release),
published on PyPI. The backend configures it through `WAGTAIL_HEADLESS_SEO`
and hooks.

**Consequences.** The package never imports starter code and versions
independently; sites upgrade it like any dependency (see
[UPGRADING.md](UPGRADING.md)).

**Rejected.** Keeping it inside the backend (not reusable, not tested across
Wagtail versions). CodeRed's `wagtail-seo` (renders templates; not headless).

## 14. Staging mode

**Context.** A new site lives on a testing subdomain while content is entered,
then goes live with the same content. Search engines must not index the
testing host, before or after launch.

**Decision.** A site status (staging or live, default staging) in the SEO
package's settings, changed only through the go-live checklist. Staging
means noindex everywhere, no trackers, no sitemap in robots.txt and no
IndexNow. Going live triggers a full rebuild and an IndexNow announcement.
After launch, every host except the production host stays noindex.

**Consequences.** The production URL is set early (it is allowed in staging)
so canonical URLs are right from the start. Gates enforce the rules on every
build.

**Rejected.** `Disallow: /` in robots.txt (blocked pages can still be indexed
from links, because crawlers never see the noindex). Password-protecting
staging (gets in the way of clients reviewing content).

## 15. Trackers by ID, consent banner off by default

**Context.** Sites need GA4, GTM or a Meta Pixel; free-form script boxes are
a security and performance risk. Most of the agency's sites serve audiences
for which a consent banner is not required.

**Decision.** Only GA4, GTM and Meta Pixel, configured by validated IDs and
loaded after the page is idle. An optional consent banner (Google Consent
Mode v2 defaulting to denied) is off by default.

**Consequences.** Sites with EU or UK audiences must turn the banner on.
Anything beyond the three trackers goes through GTM.

**Rejected.** A free-form script field. A third-party consent platform.

## 16. Version policy: Wagtail LTS, Astro latest

**Context.** The CMS should change rarely across dozens of sites; Astro's
incremental builds are new and improve quickly.

**Decision.** Wagtail (and Django) follow the latest LTS release only. Astro,
`@astrojs/cloudflare` and `cf` follow their latest releases, pinned exactly.

**Consequences.** Backend upgrades are planned events every LTS cycle;
Dependabot ignores Wagtail and Django minor and major updates. Frontend
upgrades are frequent and each one is followed by a full rebuild.
`experimental.incrementalBuild` is mitigated by exact pins, gates, periodic
full builds and the `ASTRO_INCREMENTAL=0` kill switch.

**Rejected.** Latest Wagtail (upgrade churn across every site). Holding
Astro back (missing incremental build fixes).
