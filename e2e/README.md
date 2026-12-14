# End-to-end tests and benchmark

The real Wagtail backend and the real frontend build, together. Three scripts,
each run from the repository root:

| Command | What it does | Time | In CI |
| --- | --- | --- | --- |
| `node e2e/run.mjs` | The scenario suite: content changes in Wagtail, then a production build after each | about 1–2 min | yes (`e2e` job) |
| `node e2e/runtime.mjs` | The built Worker in workerd: media from local R2, previews, forms | about 1 min | no |
| `node e2e/benchmark.mjs --pages 5000` | Timings and memory with N generated pages | 5000 pages: about 15 min | no |

Each one works in a new temp directory (a SQLite database, media files and a
private copy of `frontend/`), stops everything it starts and deletes the
directory when it ends, also on failure or Ctrl+C. Set `E2E_KEEP=1` to keep the
directory for inspection.

Requirements: Linux or macOS (the benchmark reads memory from `/proc`, so
Linux only), Node 24, pnpm and uv, with `uv sync` done in `backend/` and
`pnpm install` done once in `frontend/` (the copies install from the pnpm
store, offline when they can). No Cloudflare account and no network calls to
Cloudflare: the deploy hook and the build status API are a local stand-in,
and IndexNow points at an `.invalid` host.

## How it is wired

- **Backend**: `e2e/backend_settings.py` (the local settings plus a temp SQLite
  database and `MEDIA_ROOT`), migrated and seeded with `seed_demo`, served by
  `runserver` (the benchmark uses gunicorn with production's worker settings
  and `DEBUG` off). Build, preview and form-signing secrets are fixed test
  values from `lib/backend.mjs`.
- **Content changes**: `e2e/cms.py` makes them through Django the way editors
  do (revisions, publish, unpublish, snippets, settings, the redirects model,
  the SEO package's go-live view).
- **Frontend**: `frontend/` copied without `node_modules`, build output, caches,
  generated files or env files, then built with `pnpm build`: the production
  wrapper, with the full or incremental decision, the incremental cache and
  all five gates. The suite reads the wrapper's log to see which entries were
  fetched and which pages were rendered or restored.
- **Deploy hook and build status**: `lib/hook.mjs`, a local HTTP server
  answering like Cloudflare's Workers Builds hook (the suite counts the
  calls) and its build status API (every triggered build succeeded). The
  backend gets test credentials and `CLOUDFLARE_API_URL` pointing there, so
  build tracking, a go-live requirement, is on.

### How a content change reaches a build

A change marks snapshot keys dirty. Two paths take it from there:

1. **The manifest drains dirty keys before it answers.** A build therefore
   always sees current content, even when no task worker runs. Scenario 3
   relies on this: it publishes a page and builds without running anything
   else.
2. **The task worker or `manage.py tick` does the rest**: it calls the deploy
   hook (debounced), and it runs the background tasks Wagtail queues,
   including the **reference index update**. The reference index is how the
   backend knows which pages use an image or a snippet, so without the worker
   or the tick, editing an image or a Person does not mark the pages that use
   them. In production both run (`worker.service`, `tick.timer`); in local
   development, run `uv run python manage.py db_worker` or call `tick` now and
   then. `seed_demo` runs the tasks it queues itself.

`cms.py` therefore runs `manage.py tick` after each change, as production
would (`--no-tick` skips it, which scenario 3 uses).

## The scenarios (`run.mjs`)

| # | Change | Checked |
| --- | --- | --- |
| 1 | First build | Full build, every manifest entry fetched and rendered, all gates pass |
| 2 | Nothing | Incremental: nothing fetched, nothing rendered, every page restored, all gates pass |
| 3 | Edit and publish one page, no worker | Only that entry fetched and rendered; the next tick calls the deploy hook once |
| 4 | Save a draft | No hook call, nothing fetched or rendered, the draft is not in the output |
| 5 | Footer settings | One hook call; nothing fetched, every page rendered (globals changed) |
| 6 | Rename a Person snippet | The two articles by that person and the journal index fetched and rendered with the new name, nothing else |
| 7 | Image focal point | Exactly the pages that show the image (home, about, the article, the journal index) fetched and rendered |
| 8 | Unpublish an article | Gone from the output, sitemap, `llms.txt` and the journal index; its index re-rendered |
| 9a | Add a section with a child, linked from the home page | The two new pages and the home page fetched and rendered |
| 9 | Change the section's slug | Section, child and linking page fetched; old paths gone; automatic redirects for the section and its child; the home page links to the new path |
| 10 | Add a redirect | In `_redirects`, no page rendered |
| 10b | Add a redirect from a live page's address | Left out of `_redirects` (the page wins, as in Wagtail), the page still built, `check:redirects` passes, the admin's list of ignored redirects gives the reason |
| 10c | Add redirects from `/robots.txt` and `/index.html` | `/robots.txt` left out (the website serves it) and listed with the reason; `/index.html / 301` kept (Cloudflare serves the home page at `/`); `check:redirects` passes |
| 11 | Backend stopped | The build fails with a clear message, the previous output stays intact; after a restart the next build succeeds without fetching or rendering anything (the incremental cache was kept) |
| 12 | Go live (SEO package view) | One hook call; a full build that warns about the empty `FORMS_ALERT_EMAIL` (the site has a form) but never fails for it, every page rendered, `robots.txt` with `Sitemap:` and `Content-Signal`, no `noindex` page, `X-Robots-Tag` lifted on the production host only, the IndexNow key file, `check:seo` reports live |
| 13 | Wrong build token | Fails at once with HTTP 401 (no retries), previous output intact |

## Runtime smoke test (`runtime.mjs`)

Builds the site against the backend, writes a `.dev.vars` with test secrets
into the copy, uploads an image into local R2 (`cf r2 objects put --local`)
and starts `astro preview`, which runs the built Worker in workerd with
Miniflare's local bindings. Then:

- **Media**: `/media/...` serves the R2 object with its content type, an
  immutable cache lifetime and `noindex` off the production host; conditional
  requests give 304, ranges 206, a missing key 404.
- **Previews**: `cms.py preview-url` asks Wagtail for the preview redirect of
  an unsaved edit, the Worker's `/api/preview/` renders it with
  `CMS_PREVIEW_TOKEN` (`no-store`, `noindex`, framed only by the CMS); unknown
  tokens and incomplete links get short error pages; the preview token cannot
  read the manifest.
- **Forms in workerd**: 405 for GET, 404 for an unknown form, 403 without a
  Turnstile token, the honeypot, the 303 back to the form without JavaScript.
- **Forms in Node**: the form endpoint and the queue consumer
  (`src/lib/forms/submit.ts`, `consumer.ts`) with a stubbed Siteverify, a
  recording queue and mailer, delivering to the real backend: stored as a
  Wagtail `FormSubmission`, a repeated delivery stored once, a wrong signing
  secret retried.

What it cannot do locally: a submission that passes Turnstile inside workerd,
because Siteverify is a call to Cloudflare even with the test keys; and so
the queue consumer does not run inside workerd either. Hence the Node half.

## Benchmark (`benchmark.mjs`)

```sh
node e2e/benchmark.mjs --pages 5000      # --runs 5 (requests per timing)
```

`manage.py seed_benchmark --pages N` adds N generated pages to the demo
content: 60 % standard pages in sections of 50 and 40 % articles in journals
of 250, each with rich text, images, a document link and a link to the page
before it. It needs a fresh database. The script then measures
`rebuild_snapshots`, the manifest, a batch of 100 entries, and four builds:
full, unchanged, one page changed, globals changed. Memory is resident memory
sampled every 100 ms: of the largest process, and of all of the build's
processes together (an upper bound, since shared memory counts twice).

### Results

December 2026, on a laptop (Intel i7-1165G7, 4 cores / 8 threads, 16 GB,
SSD), Node 24, Python 3.14, SQLite. Times are wall clock; "fetched" counts
entries downloaded from the CMS, "rendered" and "restored" count pages.

| Measure | 1000 pages (1020 entries) | 5000 pages (5074 entries) |
| --- | --- | --- |
| `seed_benchmark` (create pages, snapshots, search index) | 61 s | 355 s |
| `rebuild_snapshots` | 14.1 s, peak 113 MiB | 67.4 s, peak 115 MiB |
| Manifest response (median of 5) | 9 ms, 166 KB | 24 ms, 832 KB |
| Entries batch of 100 (median of 5) | 10 ms, 501 KB | 13 ms, 501 KB |
| Full build | 8.8 s: 1020 fetched, 1020 rendered | 26.7 s: 5074 fetched, 5074 rendered |
| Incremental, nothing changed | 4.0 s: 0 fetched, 0 rendered | 8.4 s: 0 fetched, 0 rendered |
| Incremental, one page changed | 3.9 s: 1 fetched, 1 rendered | 8.0 s: 1 fetched, 1 rendered |
| Incremental, globals changed | 7.6 s: 0 fetched, 1020 rendered | 23.8 s: 0 fetched, 5074 rendered |
| Build peak memory, largest process / all processes | 810 / 1295 MiB | 1327 / 2073 MiB |
| Backend peak memory (gunicorn worker) | 126 MiB | 131 MiB |

Reading it: an incremental build costs a fixed few seconds (bundling, the
gates) plus time for the pages restored from the cache; it grows with the
site, not with the change. A globals change renders every page but downloads
nothing. Re-serializing an entry takes about 13 ms (`rebuild_snapshots`,
also what the nightly `verify_snapshots` does), so it is minutes, not hours,
even for large sites; normal edits re-serialize only the entries they touch.
