# Frontend: rules for agents

The root [AGENTS.md](../AGENTS.md) applies; [README.md](README.md) describes
the Worker, bindings and local runs. Specific to `frontend/`:

- **Production builds run `pnpm run build`** (`scripts/build.mjs`), never
  `astro build` or `npx cf build` directly: the wrapper chooses full or
  incremental, runs the gates and restores the previous output on failure.
- **Validate before use.** Every CMS field the site renders is in
  `src/lib/cms/schemas.ts`. After changing a schema, run
  `pnpm contract:check` against the backend's fixtures.
- **New page type or block:** add it to `PAGE_TYPES` / `BLOCK_TYPES` and the
  schemas, then to `src/templates/PageTemplate.astro` or
  `src/components/Blocks.astro`. Unknown types fail the build on purpose.
- **Inputs Astro does not track force a full build.** Astro's incremental
  cache hashes page code and some config, not middleware, integrations,
  content schemas or environment values. `scripts/lib/fingerprint.mjs` lists
  what the wrapper hashes instead; when you add such an input (a new
  middleware folder, an env variable that changes output), add it there.
  `PUBLIC_*` variables are included automatically.
- **Worker code stays small and content-free.** `src/worker.ts` and routes
  with `prerender = false` must not import `astro:content` or
  `src/lib/site.ts`; data the Worker needs is written to `src/generated/` by
  the loaders (never committed).
- **Images go through `CmsImage` / `src/lib/images.ts`.** No `astro:assets`,
  no fetching media at build time.
- **Keep the gates.** Add new ones to `scripts/gates/index.mjs`; do not relax
  `check:seo` (staging and indexing rules) or `check:bundle`.
- **Pin exact versions** in `package.json` (Astro, `@astrojs/cloudflare`
  and `cf` follow their latest releases).
