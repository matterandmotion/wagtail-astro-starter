# Deploying a site

The checklist for a new site, from an empty repository to a live site. The
VPS side is described in detail in [ops/README.md](../ops/README.md); this
document ties it to Cloudflare and the admin. How the parts work is in
[ARCHITECTURE.md](ARCHITECTURE.md).

## Names used below

| Name | Example | Rules |
| --- | --- | --- |
| site name (Linux user, database, ops scripts) | `example_co` | lowercase letters, digits, `_`; starts with a letter; at most 31 characters |
| Worker name (`SITE` in `frontend/cloudflare.config.ts`) | `example-co` | also prefixes the bucket and queues |
| CMS domain (proxied through Cloudflare) | `cms.example.com` | |
| staging host (on the agency's zone) | `example-co.staging.agency.example` | |
| production URL | `https://www.example.com` | https, no port, no path |

The Cloudflare resources are named after the Worker: bucket
`example-co-media`, queues `example-co-forms` and `example-co-forms-dlq`.

## 1. Create the site repository

Create it from the starter **with its history**, so later starter releases
can be merged ([UPGRADING.md](UPGRADING.md)). GitHub's "Use this template"
drops the history; do not use it.

```sh
git clone --origin starter --no-tags https://github.com/matterandmotion/wagtail-astro-starter.git example-co
cd example-co
# Starter tags are kept as starter/vX.Y.Z: a v* tag in the site repository deploys its backend.
git config --add remote.starter.fetch '+refs/tags/*:refs/tags/starter/*'
git fetch starter
git switch -C main starter/vX.Y.Z        # the starter release to start from
git remote add origin git@github.com:example/example-co.git
git push -u origin main
```

Then edit the per-site block at the top of `frontend/cloudflare.config.ts`:

- `SITE`: the Worker name;
- `FORMS_FROM_EMAIL`: the sender of form notifications, on a domain you will
  onboard to Email Service;
- `FORMS_ALERT_EMAIL`: who hears about submissions that could not be stored.
  While it is empty, every build of a site with a form warns (the
  submissions are then only kept in R2); set it before the site goes live.

Commit and push. Two other places carry the starter's own values:

- `.github/dependabot.yml` opens its weekly pull requests against a `dev`
  branch. Create one (`git push origin main:dev`), or change every
  `target-branch` to `main`; without the branch Dependabot opens nothing.
- `IMAGE_RESIZE_TOOL_URL` in `backend/config/settings/base.py` points at the
  starter authors' image resizing tool, which the admin links to when an
  image is too large. Change it there to point elsewhere, or set it to `""`
  for no link.

Nothing else in the repository is site-specific.

## 2. Cloudflare: storage, queues, email, Turnstile

Log in once with `npx cf auth login` (from `frontend/`), then:

1. **R2 bucket**, private (no public access, no `r2.dev` URL):
   `npx cf r2 buckets create --name example-co-media`
2. **Lifecycle rule** on the bucket: form submissions the CMS could not
   store are kept under `form-dead-letters/` and hold personal data, so
   delete them after 30 days. In the dashboard: R2 › the bucket › Settings ›
   Object lifecycle rules › **Add rule**, prefix `form-dead-letters/`,
   expire objects 30 days after upload. Or with the CLI; `replace` sets the
   bucket's whole lifecycle configuration, so it restates R2's default rule
   that aborts unfinished multipart uploads after 7 days:

   ```sh
   npx cf r2 buckets lifecycle replace example-co-media --rules '[
     {"id": "Abort unfinished multipart uploads", "enabled": true, "conditions": {"prefix": ""},
      "abortMultipartUploadsTransition": {"condition": {"type": "Age", "maxAge": 604800}}},
     {"id": "Delete form dead letters", "enabled": true, "conditions": {"prefix": "form-dead-letters/"},
      "deleteObjectsTransition": {"condition": {"type": "Age", "maxAge": 2592000}}}
   ]'
   npx cf r2 buckets lifecycle get example-co-media
   ```

3. **R2 API token** for the backend: R2 › Manage API tokens › create a token
   with *Object Read & Write* on that bucket only. Note the access key ID, the
   secret access key and the account ID.
4. **Queues**, both created explicitly before the first deploy (the Worker
   binds and consumes both):
   `npx cf queues create --queue-name example-co-forms` and
   `npx cf queues create --queue-name example-co-forms-dlq`
5. **Email Service**: onboard the domain of `FORMS_FROM_EMAIL`. Sending to
   addresses that are not verified on the account needs the Workers Paid plan.
6. **Turnstile**: create a widget whose hostnames include the staging host
   and the production host(s). Note the site key and the secret key.

## 3. VPS: the backend

Follow [ops/README.md](../ops/README.md), "Adding a site" (bootstrap the VPS
first if it is new). In short:

1. In the CMS domain's Cloudflare zone, create a **proxied** DNS record for
   `cms.example.com` pointing at the VPS, set SSL/TLS to **Full (strict)**,
   create an **Origin CA certificate** and install it on the VPS.
2. Run `ops/site/provision.sh example_co --domain cms.example.com --repo … --deploy-key … --tls-cert … --tls-key …`.
   It generates `SECRET_KEY`, `HEADLESS_BUILD_TOKEN`,
   `HEADLESS_PREVIEW_TOKEN` and `FORMS_SIGNING_SECRET` and prints what is
   left to do.
3. Add the printed read-only key to the repository as a deploy key.
4. Fill in the site's env file with `sudoedit /etc/wagtail-sites/env/example_co.env`
   (root-owned, readable by the site; the site itself cannot change it):

   | Variable | Value |
   | --- | --- |
   | `FRONTEND_URL` | `https://example-co.staging.agency.example` (the staging host until go-live) |
   | `R2_ACCOUNT_ID`, `R2_BUCKET`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | from step 2.3 |
   | `CLOUDFLARE_DEPLOY_HOOK_URL`, `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | leave empty for now (step 5) |

5. In GitHub: repository variables `DEPLOY_HOST`, `DEPLOY_USER`
   (`example_co`) and `DEPLOY_PORT` if not 22; an environment named
   `production` with the secrets `DEPLOY_SSH_KEY` and `DEPLOY_KNOWN_HOSTS`.
6. Deploy: run the **Deploy backend** workflow with ref `main`, or push a tag
   `v*`. Then create the first admin user (command in ops/README.md).
7. In the admin:
   - **Settings › Sites**: site name (it appears in page titles and structured
     data) and hostname (`www.example.com`, port 443);
   - **Settings › Site status**: the production URL,
     `https://www.example.com`. Setting it in staging is safe and makes
     canonical URLs and structured data right from the start.

## 4. Cloudflare: the Worker

1. **Workers & Pages › Create › Import a repository**: pick the site
   repository and name the Worker exactly `SITE`. Build settings:

   | Setting | Value |
   | --- | --- |
   | Root directory | `frontend` |
   | Build command | `pnpm run build` (the wrapper; `npx cf build` would skip it and the gates) |
   | Deploy command | `npx cf deploy --prebuilt` |
   | Production branch | `main` |
   | Branch control › Enable Preview Builds | off (the Worker has no preview URLs) |
   | Build cache | **Enable** (it keeps `node_modules/.astro`, where incremental builds keep their state) |

2. **Build variables and secrets** (Settings › Build):

   | Variable | Value |
   | --- | --- |
   | `CMS_URL` | `https://cms.example.com` (also becomes the Worker's `CMS_URL`) |
   | `CMS_BUILD_TOKEN` | the backend's `HEADLESS_BUILD_TOKEN`, as a **secret** |
   | `PUBLIC_TURNSTILE_SITE_KEY` | the Turnstile site key |
   | `CMS_TIMEOUT_MS`, `SITE_URL`, `ASTRO_INCREMENTAL` | optional, see `frontend/.env.example` |

3. Run the first build. It must pass (the backend is up and has a home page).
   A warning about missing Worker secrets during prerendering is harmless.
4. **Worker secrets** (Settings › Variables and Secrets, or
   `npx cf workers secrets update <NAME> --worker example-co --type secret_text --text …`;
   the CLI form leaves the value in your shell history):

   | Secret | Value |
   | --- | --- |
   | `CMS_PREVIEW_TOKEN` | the backend's `HEADLESS_PREVIEW_TOKEN` (not the build token) |
   | `TURNSTILE_SECRET_KEY` | the Turnstile secret key |
   | `FORMS_SIGNING_SECRET` | the backend's `FORMS_SIGNING_SECRET` |

5. **Custom domain** (Settings › Domains & Routes): add the staging host.
   Cloudflare creates the DNS record and certificate; the hostname must not
   already have a CNAME record. `workers.dev` and preview URLs stay off.

Image transformations are enabled for the Worker by `cloudflare.config.ts`;
`/media/` is on the site's own hostname, so transformations always use a
same-zone source.

## 5. Connect the backend to Workers Builds

1. Worker › Settings › Builds › **Deploy Hooks**: create a hook for `main`
   and copy its URL. It is a credential: anyone with it can start builds.
2. Create a **user API token** (My Profile › API Tokens) with the account
   permission **Workers CI Read**.
3. In `/etc/wagtail-sites/env/example_co.env` (`sudoedit`) set `CLOUDFLARE_DEPLOY_HOOK_URL`,
   `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN`, then
   `sudo systemctl try-restart site-example_co-web`.

## 6. Check the staging site

- Admin › **Deployments** › **Rebuild now**: the deployment goes from
  Queued to Building to Succeeded.
- The staging host serves the site, and
  `curl -sI https://example-co.staging.agency.example/` shows
  `x-robots-tag: noindex, nofollow`. The admin shows the staging banner.
- Edit and publish a page: about a minute later a deployment appears. In
  the Workers Builds log the content sync fetches only the changed entries
  (`pages: 1 fetched, …` for a page no other page embeds) and only those
  pages render; the rest are `restored` from the cache.
- Open a preview from the page editor: it renders on the staging host.
- Upload an image: its thumbnail in the admin and the image on the site load
  (both through the Worker's `/media/`).
- Submit the contact form: the notification email arrives, and the
  submission appears in the admin under **Forms** shortly after.

Editors can now enter content. Put their accounts in Wagtail's **Editors**
or **Moderators** group: both can also open Deployments, trigger rebuilds
and review form submissions. Any other group needs those permissions
granted in Settings › Groups. See [guides/editors.md](guides/editors.md).

## Go-live

Before launch day, make sure the production domain's zone is active in the
same Cloudflare account (Workers custom domains need it) and plan the DNS
change: an existing record for the hostname must be removed before the
custom domain can be added.

1. **Turnstile**: the widget lists the production hostname(s).
2. **Worker › Domains & Routes**: add `www.example.com` as a custom domain.
   For the apex (`example.com`), either attach it too or redirect it with a
   rule; any host other than the production host stays noindex.
3. **Settings › Site status**: the production URL matches exactly
   (`https://www.example.com`, no port, no path). The live host rule in
   `_headers` depends on it.
4. **Backend**: set `FRONTEND_URL=https://www.example.com` in
   `/etc/wagtail-sites/env/example_co.env` (`sudoedit`) and run
   `sudo systemctl try-restart site-example_co-web`. Previews and admin media
   links now use the production domain (media paths do not change).
5. **Settings › Go-live checklist**: review the checks (required: production
   URL, deploy hook, build tracking (`CLOUDFLARE_ACCOUNT_ID` and
   `CLOUDFLARE_API_TOKEN`, step 5); recommended: previews on the production
   domain, organization name, default description and share image,
   analytics), and check that `FORMS_ALERT_EMAIL` is set in
   `frontend/cloudflare.config.ts` if the site has a form (every build
   warns without it). Then **Go live**. This generates the IndexNow key and
   requests a full rebuild.
6. **Deployments**: wait for the full rebuild to succeed. Every page URL is
   then submitted to IndexNow automatically.
7. **Staging host**: remove it from the Worker's domains, create a proxied
   DNS record for it in the agency zone (an `AAAA` record to `100::` works
   for redirect-only hostnames), and add a Single Redirect rule: requests for
   that hostname go to `https://www.example.com` plus the same path, 301,
   keeping the query string. (Without the redirect it would still be
   noindex.)
8. **Verify**:
   - `curl -sI https://www.example.com/` has no `x-robots-tag`; the staging
     host answers 301;
   - a page's source has `<meta name="robots" content="index, follow">` and
     a canonical URL on `https://www.example.com/`;
   - `/robots.txt` ends with `Sitemap: https://www.example.com/sitemap.xml`,
     and `/sitemap.xml` lists the pages;
   - `/{IndexNow key}.txt` returns the key shown in Settings › Site status;
   - analytics see a visit (if configured);
   - a form submission still arrives;
   - add the site to Google Search Console and Bing Webmaster Tools (the
     verification codes in Settings › Search & social are rendered only on
     a live site) and submit the sitemap.

**Back to staging**, if needed: Settings › Go-live checklist › **Return to
staging** (another full rebuild; every page is noindex again).
