# wagtail-astro-starter

An opinionated monorepo starter for marketing and portfolio sites: Wagtail as a
headless CMS on a shared VPS, Astro built to static files and served by a
Cloudflare Worker, media in Cloudflare R2.

## Who it is for

It fits best when one team runs many sites from the same starter:

- an agency with tens of new and existing sites, each its own repository built
  from this starter and upgraded from it one release at a time;
- backends that share one VPS (systemd, one Nginx, one PostgreSQL), each
  starting on demand and stopping when idle;
- frontends on Cloudflare (Workers, Workers Builds, R2, Queues, Email Service,
  Turnstile, image transformations), on the Workers Paid plan.

It is not built for multi-site Wagtail (one site per backend), server-rendered
personalisation, or multilingual sites out of the box (see the
[multilingual guide](docs/guides/multilingual.md)).

## Architecture

```mermaid
flowchart LR
  editor([Editor]) --> admin
  subgraph vps [Shared VPS]
    admin["Wagtail admin and headless API<br/>cms.example.com"]
    admin --- pg[("PostgreSQL")]
  end
  admin -->|"uploads"| r2[("R2 bucket (private)")]
  admin -->|"deploy hook"| builds["Workers Builds"]
  builds -->|"manifest, changed entries"| admin
  builds -->|"static pages + Worker"| worker
  visitor([Visitor]) --> worker["Site Worker<br/>www.example.com"]
  worker -->|"/media/*"| r2
  worker -->|"/api/preview/"| admin
  worker -->|"/api/forms/"| queue[["Queue"]]
  queue -->|"signed delivery"| admin
```

Editors work in Wagtail. Publishing updates a stored JSON snapshot of every
affected page and, about a minute later, calls the Worker's deploy hook.
Workers Builds runs the Astro build, which asks the backend for a manifest of
page hashes, fetches only the pages that changed and re-renders only those.
Visitors get static files from Cloudflare; the Worker handles only media,
previews and form posts. The backend is never on the visitor's path.

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Key properties

- **Incremental builds.** A manifest diff fetches only changed pages, and each
  page's Astro `cacheKey` (its content hash plus the site-wide hash) lets
  Astro skip unchanged pages. The build wrapper forces a full build when
  something Astro cannot track changes, when an editor asks for one, or after
  7 days.
- **Fail-closed builds.** Backend down, timeout, wrong token, schema mismatch,
  count mismatch or a failed post-build check: the build fails and the
  previous deployment stays live. It never ships empty or partial content.
- **Zero media downloads.** Pages reference `/media/...` and Cloudflare
  image transformation URLs; the build never fetches an image.
- **Staging mode.** New sites start in staging on a testing subdomain:
  noindex on every page and host, no analytics, no sitemap in robots.txt.
  Going live is a checklist in the admin and a full rebuild.
- **SEO, GEO and AEO built in.** Page fields with previews, site settings,
  linked JSON-LD, robots.txt with AI crawler controls, llms.txt, sitemaps
  and IndexNow, from the [`wagtail-headless-seo`](packages/wagtail-headless-seo/README.md)
  package. GA4, GTM and Meta Pixel by ID only, with an optional consent banner
  (off by default).
- **Forms that never wait for the backend.** The Worker checks Turnstile,
  validates, queues the submission and emails the notification; a queue
  consumer stores it in Wagtail later, with retries and a dead-letter alert.
- **Idle backends.** Each backend starts on its first request (about a
  second) and stops after 15 idle minutes, so dozens of sites fit on one VPS.

## Repository layout

```
backend/                     Wagtail 7.4 LTS on Django 5.2, Python 3.14, uv
  config/                    settings (WORK_ENV = local | test | production)
  headless/                  headless API, snapshots, builds, form intake
  pages/                     page types, blocks, demo content
  site_settings/             navigation, footer, tracking, image settings
frontend/                    Astro on Cloudflare Workers, pnpm (standalone project)
  src/lib/cms/               API client, zod schemas, content sync
  src/pages/[...path].astro  every CMS page
  src/worker.ts              Worker entrypoint: media, queue consumers
  scripts/                   build wrapper, post-build gates, mock CMS
packages/wagtail-headless-seo/  reusable SEO app (to be published on PyPI)
contract/                    API contract and fixtures shared by both sides
ops/                         VPS bootstrap, site provisioning, deploy, systemd, Nginx
docs/                        architecture, decisions, deployment, runbooks, guides
e2e/                         end-to-end suite: real backend, real incremental builds
.github/workflows/           CI and backend deploy
```

## Quick start (local development)

You need [uv](https://docs.astral.sh/uv/) (it installs Python 3.14 from
`backend/.python-version`), Node 24.22 or newer and pnpm 11 (the version is
pinned in `frontend/package.json`).

**Backend** (SQLite, files on disk):

```sh
cd backend
cp .env.example .env
# In .env, set HEADLESS_BUILD_TOKEN, HEADLESS_PREVIEW_TOKEN and
# FORMS_SIGNING_SECRET to local values. Edit the lines in place: with
# --env-file the first occurrence of a variable wins.
uv sync
uv run --env-file .env python manage.py migrate
uv run --env-file .env python manage.py seed_demo
uv run --env-file .env python manage.py createsuperuser
uv run --env-file .env python manage.py runserver
```

The admin is at <http://127.0.0.1:8000/admin/>. Background tasks (snapshot
updates, Wagtail's reference index, build triggers) wait in the database, so
keep `uv run --env-file .env python manage.py db_worker` running in another
terminal next to `runserver` (or run `manage.py tick` now and then). Without
it, a change to a person, image or snippet does not reach the pages that
show it. Without a deploy hook, builds are recorded as skipped.

**Frontend**, in a second terminal:

```sh
cd frontend
pnpm install
cp .env.example .env
cp .dev.vars.example .dev.vars
# .env:      CMS_URL=http://127.0.0.1:8000, CMS_BUILD_TOKEN=<HEADLESS_BUILD_TOKEN>,
#            IMAGE_TRANSFORMS=off (there is no /cdn-cgi/image/ locally)
# .dev.vars: CMS_PREVIEW_TOKEN=<HEADLESS_PREVIEW_TOKEN>,
#            FORMS_SIGNING_SECRET=<the backend's FORMS_SIGNING_SECRET>
pnpm dev   # syncs the content from the CMS on start
```

The site is at <http://localhost:4321/>; `/media/` is proxied to Django, and
previews from the Wagtail admin open there. `pnpm build && pnpm preview` runs
the production build (with all gates) and the built Worker locally. Without
a backend, `pnpm build:mock` builds against a mock CMS. See
[frontend/README.md](frontend/README.md).

## Documentation

| Document | For |
| --- | --- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | how content, builds, media, previews, forms and staging work, and what each failure does |
| [docs/DECISIONS.md](docs/DECISIONS.md) | why it is built this way, and what was rejected |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | setting up a new site, first deploy, going live |
| [docs/RUNBOOKS.md](docs/RUNBOOKS.md) | symptom, check, fix |
| [docs/UPGRADING.md](docs/UPGRADING.md) | version policy, upgrading the starter and rolling it into site repositories |
| [docs/guides/editors.md](docs/guides/editors.md) | content editors |
| [docs/guides/multilingual.md](docs/guides/multilingual.md) | adding languages to a site (guide, not shipped code) |
| [contract/README.md](contract/README.md) | the backend ↔ frontend API |
| [ops/README.md](ops/README.md) | the VPS: setup, sites, deploys, backups |
| [frontend/README.md](frontend/README.md) | the Worker, bindings, local preview |
| [packages/wagtail-headless-seo/README.md](packages/wagtail-headless-seo/README.md) | the SEO package |
| [AGENTS.md](AGENTS.md) | rules and checks for coding agents (and humans) |

## Version policy

Wagtail follows the latest **LTS** release only (7.4 now, with Django 5.2 LTS
and Python 3.14). Astro follows the **latest** release (7.5 now), with exact
versions pinned. Details: [docs/UPGRADING.md](docs/UPGRADING.md).

## Licence

MIT. See [LICENSE](LICENSE).
