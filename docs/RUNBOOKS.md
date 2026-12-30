# Runbooks

Symptom → check → fix. `X` is the site name (`example_co`). Commands on the
VPS run as an admin user with sudo. To run a management command with the
site's environment, use the `systemd-run` command from "Adding a site" in
[ops/README.md](../ops/README.md); it is abbreviated `manage.py …` below.

Where to look:

| What | Where |
| --- | --- |
| deployments and build outcomes | admin › Deployments |
| build logs | the Worker's build history in Cloudflare |
| Worker logs (forms, media, previews) | the Worker's Observability tab in Cloudflare (enabled in `cloudflare.config.ts`) |
| backend logs | `sudo journalctl -u site-X-web -u site-X-worker` |
| timers | `sudo journalctl -u site-X-tick -u site-X-verify` |
| deploys | `sudo journalctl -t site-X-deploy`, `/srv/sites/X/deploys.log` |

## Build failing

The wrapper prints `[build] failed: …` as its last line, and the reason a
build was full or incremental at the top. An incremental `astro build` that
exited with an error after the content synced has already been retried once
as a full build (`[build] retrying as a full build`); a failed gate is not
retried. The previous deployment stays live, the next build is a full one,
and editors see "The website was not updated" on the dashboard until a
deployment succeeds. A build started by a push to the repository is not a
deployment in the admin: its failure shows only in Cloudflare.

| Error contains | Cause | Fix |
| --- | --- | --- |
| `Missing CMS_URL` or `Missing CMS_BUILD_TOKEN` | build variables not set | set them in Workers Builds › Build variables and secrets |
| `timed out after` / `network error`, after retries | backend unreachable | see [Backend not waking](#backend-not-waking); then **Rebuild now** |
| `HTTP 401 (unauthorized` | `CMS_BUILD_TOKEN` ≠ backend `HEADLESS_BUILD_TOKEN` | copy the value from `/etc/wagtail-sites/env/X.env` into the build secret |
| `HTTP 500 (server_error` | the backend raised an exception | backend logs (`Headless API request failed`); fix, then rebuild |
| `HTTP 502`, `HTTP 504` | Nginx could not reach the backend | see [Backend not waking](#backend-not-waking) |
| `speaks schema_version` | backend and frontend on different contract versions | deploy the matching backend or frontend ([UPGRADING.md](UPGRADING.md#the-contract)) |
| `does not match the contract` | a payload fails the zod schema (zod lists the field) | usually a backend change not yet reflected in the frontend, or bad data in the CMS; fix the serializer or schema |
| `count is` / `lists no entries` / `more than once` | inconsistent manifest | backend logs; `manage.py rebuild_snapshots --no-build`, then rebuild |
| `no longer live` / `changed while the build was syncing` | content changed during the build | nothing: the change already queued another build |
| `collides with a path the frontend owns` | a page uses a reserved top-level slug | rename the page's slug |
| `No template for page type` / no component for a block | the CMS has a type the frontend does not know | add the template or block component, or deploy the frontend that has it |
| `redirects; Cloudflare static assets allow at most 2000` | too many redirects | delete old redirects in Settings › Redirects |
| `check:links` failed | a page links to a missing page or file | fix the link in the CMS, or add a redirect |
| `check:redirects` failed | a redirect would hide a built page or file, or loops (the backend leaves those out, so this means a backend bug or a hand-made `_redirects` line) | admin › Deployments lists the redirects the backend leaves out; report the rest as a bug. A warning about a file from `public/` does not fail the build: rename the file or delete the redirect |
| `check:assets` failed | a cached page references a bundle this build did not produce | **Rebuild now** (a build after a failure is always full); if it happens again, report it as an incremental build bug |
| `check:seo` failed | indexing rules broken (staging page indexable, live site all noindex, wrong `X-Robots-Tag`) or a page missing a title, description, canonical or JSON-LD | read the listed pages; on a live site check the production URL in Settings › Site status |
| `check:bundle` failed | content data in the Worker, or Worker over budget | an on-demand route imports `astro:content` or `src/lib/site.ts`; remove the import |
| build stopped at 20 minutes | Workers Builds time limit | look at which step is slow; see whether full builds became necessary too often (the reasons at the top of the log) |

A `[build] WARNING: … FORMS_ALERT_EMAIL in cloudflare.config.ts is empty`
line does not fail the build, but nobody hears of form submissions the CMS
could not store (they are only kept in R2): set the address in
`frontend/cloudflare.config.ts` and push.

To reproduce locally, run `pnpm build` in `frontend/` with `CMS_URL` and
`CMS_BUILD_TOKEN` pointing at the site's backend (the build token only reads
content), or `pnpm build:mock` for code problems.

## Site not updating after publish

If the dashboard says **The website is not being updated**, see
[Content cannot be prepared](#content-cannot-be-prepared) first.

1. **Admin › Deployments**: is there a deployment after the publish?
   - *None*: the change did not alter any snapshot (a draft, or an edit that
     does not change the published output). If you expected one, see
     [Snapshot drift](#snapshot-drift-reported).
   - *Scheduled* for more than a few minutes: the task worker is not running
     tasks. If the backend is asleep the next `tick` (every 5 minutes) runs
     them; otherwise check `sudo journalctl -u site-X-worker`.
   - *Skipped (no deploy hook configured)*: set `CLOUDFLARE_DEPLOY_HOOK_URL`
     ([DEPLOYMENT.md](DEPLOYMENT.md#5-connect-the-backend-to-workers-builds)).
   - *Waiting to retry*: the deploy hook call failed (the message says why);
     it is retried after 1, 5 and 15 minutes.
   - *Included in a newer deployment*: it was waiting to retry when a newer
     deployment triggered a build with its changes; follow that one.
   - *Could not trigger*: every attempt failed. The hook URL is wrong or was
     deleted, or Cloudflare refused it for a while. Create a new hook if
     needed, update the variable, restart, **Rebuild now**.
   - *Queued* or *Building* for a long time: look at the build in Cloudflare.
   - *Status unknown*: `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN`
     (Workers CI Read) are not set, so the outcome is never fetched; look at
     the build in Cloudflare, and set them (going live requires them).
   - *Failed*: see [Build failing](#build-failing).
2. **Succeeded but the page looks old**: hard-reload (browsers may keep
   HTML); check whether the page's content really is in the change (the
   build log's `pages: N fetched` line). A scheduled page publishes within 5
   minutes of its time, then builds.
3. Still stale: **Full rebuild**.

## Content cannot be prepared

The dashboard and admin › Deployments say **The website is not being
updated** and name the page (with a link to edit it), the site-wide content
or the redirects that cannot be serialized, with the error. Every snapshot
update stops there, so no change reaches the website, not even to other
pages: builds fail with `HTTP 500 (server_error` from the manifest, and a
deployment ends as "Could not trigger" (`Content snapshots could not be
updated: Could not serialize page:N: …`). The traceback is in the backend
logs (`Headless API request failed`, or the failed `process_dirty_snapshots`
task in `sudo journalctl -u site-X-worker`).

1. Content the serializer cannot handle: correct it in the page or setting
   named and publish. A bug in a serializer: fix it, add a test and deploy.
2. The alert goes as soon as that content serializes, or is no longer needed
   (the page is unpublished or deleted). The next update (a publish, the
   deploy's `rebuild_snapshots`) or **Rebuild now** then brings the website
   up to date with every change made meanwhile.

## Snapshot drift reported

The nightly `verify_snapshots` logs
`Snapshot drift repaired for N keys: …`
(`sudo journalctl -u site-X-verify`). The snapshots are already repaired and
a build was scheduled; the warning means an invalidation rule missed a
dependency.

1. Find what changed shortly before for those keys (an image, a snippet, a
   setting, a page they link to) in the admin's history or logs.
2. Reproduce in a test in `backend/tests/test_invalidation.py`: change the
   object, then assert that the entry's snapshot changed.
3. Fix the rule (`headless/signals.py`, `headless/dependencies.py`, or the
   page serializer's `embedded_in()`), and roll it out like any starter fix.

A one-off drift right after a deploy that changed serializers is expected
only if `rebuild_snapshots` did not run; check the deploy log.

## Form submissions to review

**Reports › Form submissions to review** (also counted on the dashboard)
lists submissions that arrived after their form changed, was unpublished or
was deleted. They are stored with the data as the visitor sent it; their
notification email went out at the time. Contact the visitor if needed, then
**Mark as reviewed**, which deletes the list's copy of the data (for a deleted
form, the only copy). The Editors and Moderators groups may do both by
default; other groups need "Can view form intake" to see the list and "Can
change form intake" to mark entries (Settings › Groups).

## Form deliveries failing, dead-letter alert

The alert email ("Form submissions not stored") contains every affected
submission and the R2 key it is kept under
(`form-dead-letters/{date}/{submission_id}.json` in the site's bucket). The
notification emails were sent when the visitors submitted; only the records
in Wagtail are missing. The bucket's lifecycle rule deletes these objects
30 days after they were stored
([DEPLOYMENT.md](DEPLOYMENT.md#2-cloudflare-storage-queues-email-turnstile)),
so deal with them before then.

1. In the Worker logs, find `forms.delivery_retry` and
   `forms.delivery_permanent_failure` events; `detail` holds the HTTP status
   and error code:

   | Detail | Cause | Fix |
   | --- | --- | --- |
   | `HTTP 401 bad_signature` | `FORMS_SIGNING_SECRET` differs between Worker and backend, or the VPS clock is off by more than 300 s | make the secrets equal; check `timedatectl` |
   | `timed out`, `network error`, `HTTP 502/503/504` | backend not reachable | [Backend not waking](#backend-not-waking) |
   | `HTTP 500` | backend error | backend logs |
   | `HTTP 400 invalid_payload` / `too_large` | the Worker sent something the backend cannot read (a bug, or a frontend and backend on different contract versions) | enter the submission by hand; report the bug |
   | `HTTP 404` | `CMS_URL` points at the wrong place (the backend itself never answers a delivery with 404) | fix `CMS_URL`; enter the submission by hand |
   | `forms.misconfigured` | `CMS_URL` or `FORMS_SIGNING_SECRET` missing on the Worker | set it; the batch is retried hourly, so deliveries resume within an hour (each hour uses up one of the 12 retries) |

2. Retried deliveries recover by themselves once the cause is fixed (up to
   about 7 hours after submission). Dead-lettered ones do not: enter them in
   Wagtail by hand from the alert, the R2 object or the `forms.dead_letter`
   log event, then delete the R2 object (it holds personal data).
3. No alert arrived but `forms.dead_letter` events exist: look for
   `forms.dead_letter_alert_failed` (the alert is retried for about two days)
   and `forms.dead_letter_given_up` (the last attempt; the submission is in
   R2 under `archived_as`). Check that `FORMS_ALERT_EMAIL` and
   `FORMS_FROM_EMAIL` are set and allowed by Email Service.

Visitors seeing errors instead:

| Visitor gets | Worker log | Fix |
| --- | --- | --- |
| 403 "spam check failed" | `forms.turnstile_failed` | add the host to the Turnstile widget's hostnames; check `PUBLIC_TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY` belong to the same widget |
| 500 | `forms.misconfigured` (`TURNSTILE_SECRET_KEY`) | set the Worker secret |
| 503 | `forms.queue_failed`, or `forms.turnstile_failed` with reason `unavailable` | Cloudflare status; the visitor can retry |

No notification email, but the submission is in Wagtail: look for
`forms.email_failed` (sender domain not onboarded to Email Service, or a
recipient that is not allowed) or `forms.email_skipped` (no recipients on
the form, or `FORMS_FROM_EMAIL` empty).

## Backend not waking

Symptoms: the admin returns 502 or 504, builds fail with timeouts, previews
show "CMS unavailable", deliveries retry.

1. `systemctl status site-X-proxy.socket site-X-proxy.service site-X-web.service`
   and `systemctl --failed`.
2. `sudo journalctl -u site-X-web -n 100`. Common causes:
   - `Missing required environment variables: …` after editing
     `/etc/wagtail-sites/env/X.env`: fill them in (`sudoedit`);
   - `FRONTEND_URL must be an https:// URL`: set it to the frontend's
     public address (the staging host until go-live);
   - killed for memory (`MemoryMax`): raise `WEB_MEMORY_HIGH/MAX` (and, if
     the whole site hits its cap, `SITE_MEMORY_MAX`) in
     `/etc/wagtail-sites/sites/X.conf`, then redeploy the live ref;
   - a failed migration or deploy: `sudo journalctl -t site-X-deploy`.
3. Probe the backend directly:
   `sudo curl -s --unix-socket /run/wagtail-sites/X.sock -H 'X-Forwarded-Proto: https' http://cms.example.com/healthz`
   should print `{"ok": true}`; `{"ok": false}` means the database is down
   (`systemctl status postgresql`).
4. If the backend is fine but the public URL is not: `sudo nginx -t`, the
   Cloudflare DNS record (proxied) and SSL mode (Full (strict)), the Origin
   CA certificate's expiry, and `systemctl status wagtail-sites-cloudflare-ips.timer`
   (the firewall allows only Cloudflare's ranges).
5. Restart: `sudo systemctl try-restart site-X-web` restarts a running
   backend with its worker and proxy, for example after an environment
   change; an idle site is left alone and reads the file on its next start.
   `sudo systemctl restart site-X-proxy.socket` restarts only the socket
   Nginx connects to and the proxy, not gunicorn or the worker: use it when
   `systemctl status` shows the socket failed.
   `ssh X@vps.example.com rollback` returns to the previous release.

## Disk or memory pressure on the VPS

**Memory.** All backends share `site.slice` (pressure from 65% of RAM, hard
limit 70%), each with its own limits.

- `systemd-cgtop` shows the heaviest units; `sudo journalctl -k | grep -i oom`
  shows kills.
- A site that is always awake: something keeps requesting it (an uptime
  monitor on the CMS, a crawler on the admin). Check Nginx's access log.
- Lower a site's limits or idle timeout in `/etc/wagtail-sites/sites/X.conf`
  (`IDLE_TIMEOUT`, `WEB_MEMORY_*`, `TASK_MEMORY_*`), then redeploy its live
  ref.
- PostgreSQL is tuned for a 16 GB host (`ops/host/files/postgresql.conf`);
  retune on a smaller one.

**Disk.** `df -h`, then:

- `du -sh /var/backups/wagtail-sites`: lower `BACKUP_KEEP_DAYS` in
  `/etc/wagtail-sites/backup.env`;
- `du -sh /srv/sites/*/releases`: lower `KEEP_RELEASES` (minimum 2) in the
  site's `X.conf`; pruning happens on the next deploy;
- `du -sh /srv/sites/*/.cache`: `sudo -u X -H /usr/local/bin/uv cache prune`;
- `sudo journalctl --disk-usage`: `sudo journalctl --vacuum-size=1G`;
- `sudo -u postgres psql -c '\l+'` for database sizes (form submissions and
  page revisions grow).

Media is in R2 and never on the VPS.

## Restoring a database backup

Follow "Backups and restore" in [ops/README.md](../ops/README.md): stop the
site's socket and timers, `pg_restore` the dump, start them again. Then:

1. If the dump is older than the live release's migrations, deploy the
   release that matches the dump, or run `manage.py migrate`.
2. Run `manage.py rebuild_snapshots`: it regenerates every snapshot from the
   restored content and schedules a build.
3. Watch the deployment succeed. Media uploaded after the dump stays in R2
   but is no longer referenced.

## Rotating secrets

Generate values with `openssl rand -hex 32`. After editing
`/etc/wagtail-sites/env/X.env` (`sudoedit`), run `sudo systemctl try-restart site-X-web`.

| Secret | Steps | Effect in between |
| --- | --- | --- |
| build token | set `HEADLESS_BUILD_TOKEN`, restart; set the Workers Builds secret `CMS_BUILD_TOKEN`; **Rebuild now** | builds fail closed with 401; the site stays up |
| preview token | set `HEADLESS_PREVIEW_TOKEN`, restart; set the Worker secret `CMS_PREVIEW_TOKEN` | previews show an error |
| form signing secret | set the Worker secret `FORMS_SIGNING_SECRET` and the backend's `FORMS_SIGNING_SECRET`, in either order, within a few hours | deliveries get 401 and are retried; nothing is lost if both are done within the ~7-hour retry window |
| R2 keys | create a new R2 API token (Object Read & Write on the bucket), set `R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY`, restart, upload a test image, delete the old token | uploads fail until restart; the Worker reads R2 through its binding and is unaffected |
| deploy hook | create a new hook, set `CLOUDFLARE_DEPLOY_HOOK_URL`, restart, delete the old hook | builds are not triggered |
| Cloudflare API token | create a new one (Workers CI Read), set `CLOUDFLARE_API_TOKEN`, restart, revoke the old | build outcomes are not tracked; IndexNow waits for the next tracked success |
| Turnstile secret | rotate in the Turnstile dashboard, set the Worker secret `TURNSTILE_SECRET_KEY` | submissions fail with 403 |
| `SECRET_KEY` | set it, restart | every admin session and open preview link becomes invalid |

## Forcing a full rebuild

- Admin › Deployments › **Full rebuild**: bumps the manifest's
  `full_rebuild_token`, so the next build runs `astro build --force` and
  refetches everything. Use it after changes outside CMS content or when
  something looks stale. The Editors and Moderators groups may open
  Deployments and rebuild by default; other groups need "Can view
  deployment" and "Can trigger site rebuilds" (Settings › Groups).
- If the build cache itself is suspect: set the Workers Builds variable
  `ASTRO_INCREMENTAL=0`, run a build, then remove the variable. Or clear the
  cache (the Worker › Settings › Build › Build cache › Clear Cache): the next
  build is full because the wrapper's record is gone too.
- After code changes the wrapper decides by itself; the reasons are at the
  top of the build log.
