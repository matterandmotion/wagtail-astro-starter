# Backend: rules for agents

The root [AGENTS.md](../AGENTS.md) applies. Specific to `backend/`:

- **One definition of "routable" and of paths.** Use `headless.paths`
  (`routable_pages()`, `page_path()`, `routable_lookup()`) for every link,
  listing, breadcrumb and manifest row. Use `core.storage.media_path()` for
  every file; never emit R2, rendition or absolute media URLs.
- **New page type**, in this order: the model, inheriting
  `pages.models.BasePage`; its `PageSerializer` in
  `headless/serializers/pages.py` (system checks `headless.E001`/`E002` fail
  until it exists, and they stop `makemigrations` too); `makemigrations`; a
  page of the type in the demo content (`pages/demo.py`), so
  `export_contract_fixtures` puts an example in `contract/fixtures/`. Then
  the frontend: `PAGE_TYPES` and the schemas,
  `src/templates/PageTemplate.astro`, and a mock entry in
  `test/fixtures/entries/` (`test/schemas.test.ts` requires one per page
  type). If its data appears in other pages' payloads (a listing), return
  those pages from `embedded_in()`.
- **New body block**, in this order: add it to `pages.blocks.BodyBlock` and
  to `BLOCK_SERIALIZERS` (check `headless.E003` covers every StreamField of
  a page and stops `makemigrations` until the serializer exists);
  `makemigrations`, since every StreamField that uses the block needs a
  migration; use it in the demo content and regenerate the fixtures. Then
  the frontend: `BLOCK_TYPES`, `blockSchema` and `src/components/Blocks.astro`.
- **Invalidation must see every dependency.** A payload may use another
  object only if a change to it reaches the payload's snapshot: through
  Wagtail's reference index (foreign keys, choosers, rich-text links; settings
  models are registered in `HeadlessConfig.ready()`), through `embedded_in()`,
  or through an explicit rule in `headless/signals.py` /
  `headless/dependencies.py`. Add a test to `tests/test_invalidation.py` for
  each new kind of dependency. The nightly `verify_snapshots` repairs misses,
  but a miss is still a bug.
- **Serializers are deterministic.** Same content, same JSON, same hash. If
  you change the output for unchanged content, bump `SERIALIZER_VERSION`.
- **Configuration comes from the environment** (`config/env.py`). A new
  variable goes into `.env.example` with a placeholder and a comment; if
  production cannot run without it, into `require_env()` in
  `config/settings/production.py`; if it is a generated secret, into
  `ops/site/provision.sh` too.
- **Background work runs as django-tasks** (`headless/tasks.py`). Tasks must
  be safe to run late (the tick timer runs them while the backend sleeps) and
  more than once. Locally, keep `manage.py db_worker` running next to
  `runserver` (or run `manage.py tick`): snapshot updates, build triggers and
  Wagtail's reference index updates, which invalidation relies on, wait in
  the database until then.
- **The backend sends no email** (no provider). Form notifications come from
  the frontend Worker.
- Tests run with the immediate task backend (`config/settings/test.py`) on
  SQLite in memory, or on PostgreSQL when `TEST_DATABASE_NAME` (and the other
  `TEST_DATABASE_*` variables) are set; CI runs both. A throwaway server:
  `podman run -d --rm -e POSTGRES_PASSWORD=postgres -p 5432:5432 postgres:18`
  (or docker). Code must work on both: PostgreSQL rejects NUL in text, checks
  deferred foreign keys at commit and never rolls back sequences.
