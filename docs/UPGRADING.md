# Upgrading

How the starter keeps up with its dependencies, and how each site repository
takes a starter release.

## Version policy

| Component | Policy | Now |
| --- | --- | --- |
| Wagtail | latest **LTS** only; move only between LTS releases | 7.4 LTS (`>=7.4.5,<7.5`) |
| Django | the LTS release the Wagtail LTS supports | 5.2 LTS |
| Python | the newest version the Wagtail LTS supports | 3.14 |
| Astro, `@astrojs/cloudflare`, `cf` | **latest** release, pinned exactly | 7.5.1, 15.0.0, 1.1.0 |
| Node | the LTS line the adapter needs (`frontend/.node-version`, `engines`) | 24 (≥ 24.22) |
| `wagtail-headless-seo` | supports every Wagtail LTS and the latest release | 0.1.0 (to be published) |
| Other packages | latest compatible; a Wagtail package must support every LTS in use | |

Dependabot opens one grouped pull request per ecosystem each week. It skips
minor and major updates of Wagtail and Django: moving to the next LTS is a
planned upgrade, not a bump. Wagtail's admin only announces LTS releases
(`WAGTAIL_ENABLE_UPDATE_CHECK = "lts"`).

## Upgrading the starter

Work on a branch of the starter, one area at a time.

### Frontend: Astro, the adapter, `cf`

1. Read the release notes, especially anything about
   `experimental.incrementalBuild`, the content layer and the Cloudflare
   adapter.
2. Update the exact versions in `frontend/package.json` (or take the
   Dependabot pull request) and run `pnpm install`.
3. Run the gates: `pnpm check`, `pnpm test`, `pnpm build:mock`,
   `pnpm contract:check`, and `pnpm test:incremental`, which proves that an
   unchanged rebuild renders nothing, one changed entry renders one page, a
   globals change renders all, and a failed build keeps the previous output.
4. Run the site locally against a real backend (see the
   [quick start](../README.md#quick-start-local-development)) and check a
   preview and a form submission with `pnpm build && pnpm preview`.

Astro discards its incremental cache when its version or the lockfile
changes, but each site should still get a **Full rebuild** (admin ›
Deployments) once the upgrade is deployed: that runs `astro build --force`
through the wrapper and restarts its 7-day clock. Say so in the release
notes.

### Backend: Wagtail, Django, Python

**Within the LTS line** (security and bug fixes): take the Dependabot pull
request, or `uv lock --upgrade-package wagtail` in `backend/`, then run the
backend checks from [AGENTS.md](../AGENTS.md).

**To the next LTS:**

1. Read the upgrade considerations of every Wagtail release between the two
   LTS versions, and Django's release notes if Django moves too.
2. Change the constraints in `backend/pyproject.toml` (for example
   `wagtail>=8.3,<8.4`), check that every third-party package
   (wagtail-headless-preview, django-tasks, django-storages) supports the new
   LTS, and run `uv lock`.
3. Add the new LTS to the SEO package's CI matrix (`.github/workflows/ci.yml`
   and the package's own workflow) and make it pass there first.
4. Run the backend checks, including
   `makemigrations --check --dry-run`. New migrations from Wagtail run on
   deploy; any of your own must keep working with the previous release's code
   (deploys roll back code, not the database).
5. Regenerate the contract fixtures
   (`uv run python manage.py export_contract_fixtures`) and look at the diff.
   If serialized output changed for unchanged content, bump
   `SERIALIZER_VERSION` (`backend/headless/serializers/__init__.py`): every
   site then runs a full rebuild on its next build.

**A new Python version** also needs the interpreter on every VPS before any
site deploys with it: deploys never download Python. Update
`backend/.python-version` and `requires-python`, then run
`sudo PYTHON_VERSIONS="3.14 3.15" ops/host/bootstrap.sh` (with the versions
you need) on each host from the new starter checkout.

### The contract

- **Additive change** (a new field): backend first. Serialize it, regenerate
  the fixtures, then teach the frontend schema and templates to use it. Old
  frontends ignore unknown fields.
- **Breaking change** (remove, rename, change meaning): bump `SCHEMA_VERSION`
  in `backend/headless/serializers/__init__.py` and
  `frontend/src/lib/cms/schemas.ts` together. A frontend refuses to build
  against a schema version it does not know, so deploy the backend and the
  frontend of a site in the same window; the live site keeps serving the last
  good build in between.
- **Output change for the same content**: bump `SERIALIZER_VERSION`.

### Ops

Templates under `ops/site/templates/` reach each site with its next deploy.
The host kit (`deploy.sh`, `install-site-units`, everything under
`ops/host/`) does not: after a release that changes it, run
`sudo ops/host/bootstrap.sh` on every VPS from the new starter checkout
**before** deploying sites with that release. The release-specific steps
below say when.

### Releasing the starter

1. CI is green on the release commit, and `pnpm test:incremental` passes.
2. `node e2e/run.mjs` passes. It runs the real backend and real builds
   through the cases that matter: editing one page re-renders only that page,
   editing the footer re-renders every page, unpublishing removes a page, a
   stopped backend or a wrong token fails the build and keeps the previous
   output, going live rebuilds everything.
3. The contract fixtures are committed; any `SCHEMA_VERSION` or
   `SERIALIZER_VERSION` bump is intended and noted.
4. The release-specific steps below are written.
5. Tag the commit on `main` as `vX.Y.Z`. (The starter has no `DEPLOY_HOST`,
   so the deploy workflow does nothing there.)

## Rolling a release into a site repository

One site at a time. A site repository is a clone of the starter with a
`starter` remote whose tags are fetched as `starter/vX.Y.Z` (see
[DEPLOYMENT.md](DEPLOYMENT.md#1-create-the-site-repository)); for an older
clone, set it up once:

```sh
git remote add starter https://github.com/matterandmotion/wagtail-astro-starter.git
git config remote.starter.tagOpt --no-tags
git config --add remote.starter.fetch '+refs/tags/*:refs/tags/starter/*'
```

Keep starter tags out of the site's own tag namespace: a `v*` tag pushed to
the site repository deploys its backend.

1. **Merge the release** on a branch:

   ```sh
   git fetch starter
   git switch -c starter-vX.Y.Z
   git merge starter/vX.Y.Z
   ```

2. **Resolve conflicts.** Keep the site's values in the per-site block of
   `frontend/cloudflare.config.ts` and the site's own page types, blocks and
   templates. Do not hand-merge lockfiles: take either side, then run
   `uv lock` in `backend/` and `pnpm install` in `frontend/`.
3. **Read the release-specific steps** for every release you are crossing
   and do the ones marked "before deploying".
4. **Run the checks** from [AGENTS.md](../AGENTS.md) and push the branch;
   let CI pass.
5. **Deploy the backend first**: tag the branch head with the site's next
   version (`git tag v1.4.0 && git push origin v1.4.0`), or run the **Deploy
   backend** workflow with the branch as ref. The deploy migrates, rebuilds
   snapshots and triggers a frontend build if output changed.
6. **Then the frontend**: merge the branch into `main`. Workers Builds builds
   and deploys it. (If the frontend were built first and needed a field the
   old backend lacks, its build would fail closed and the site would stay as
   it was.)
7. **Full rebuild** from admin › Deployments if the release notes ask for it,
   as they do for Astro upgrades. (A `SERIALIZER_VERSION` bump needs nothing:
   it changes the manifest's `full_rebuild_token`.)
8. **Check** Deployments (the last build succeeded) and the site: a page, a
   preview, a form.

## The SEO package once it is on PyPI

`wagtail-headless-seo` lives in `packages/` and the backend installs it as an
editable path source. It is to be published on PyPI from its own repository
(`matterandmotion/wagtail-headless-seo`), with semantic versions, a
changelog and trusted publishing on `v*` tags. When it is:

1. In `backend/pyproject.toml`, remove the `[tool.uv.sources]` entry and pin
   the release, for example `"wagtail-headless-seo>=0.1,<0.2"` (while it is
   below 1.0, a minor version may break things), then run `uv lock`.
2. Remove `packages/wagtail-headless-seo` from the starter and its jobs from
   CI; deploys work without a `packages/` directory.
3. Upgrade it in sites like any dependency (Dependabot, or
   `uv lock --upgrade-package wagtail-headless-seo`), after reading its
   changelog. Its migrations run on deploy. If a release changes what it
   serializes, bump `SERIALIZER_VERSION` in the starter.

## Release-specific steps

Each starter release adds its entry here, newest first.

### Next release

- **Before deploying:** run `sudo ops/host/bootstrap.sh` on every VPS. The
  host copies of `deploy.sh` and `install-site-units` changed: deploys now
  ship `packages/` (the SEO package), and the `publish` and `sync` timers are
  replaced by one `tick` timer (removed automatically on deploy).
- **Before deploying:** sites provisioned before `HEADLESS_PREVIEW_TOKEN`
  existed: add it to `/srv/sites/<site>/shared/.env` (`openssl rand -hex 32`)
  and set the Worker secret `CMS_PREVIEW_TOKEN` to the same value. The Worker
  then no longer holds the build token.
