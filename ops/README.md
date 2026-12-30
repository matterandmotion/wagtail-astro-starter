# Backend operations

Scripts and templates for running many Wagtail backends (30–50+) on one
Ubuntu 26.04 LTS VPS: native systemd and uv (no containers), one Nginx, one
PostgreSQL 18, Cloudflare in front. Backends start on the first request and
stop after a period of inactivity, so idle sites cost almost nothing.

```
ops/
├── host/                     once per VPS (root)
│   ├── bootstrap.sh          packages, PostgreSQL, uv + Python, firewall, Nginx, sshd, sudoers
│   ├── install-site-units    root helper: validates and installs one site's systemd units
│   ├── cloudflare-ips.sh     daily: Cloudflare ranges into nftables and Nginx real-IP
│   ├── backup.sh             nightly: pg_dump of every site, copied off-site with rclone
│   ├── backup.env.example    backup settings (becomes /etc/wagtail-sites/backup.env)
│   ├── distro/ubuntu.sh      everything distribution-specific
│   └── files/                configs bootstrap.sh installs (nftables, sshd, sudoers, units, ...)
├── site/
│   ├── provision.sh          once per site (root): user, database, directories, env, keys, Nginx
│   ├── deploy.sh             every deploy (site user, via SSH): build, migrate, switch, roll back
│   └── templates/            per-site systemd units and Nginx server block
├── lib/common.sh             shared helpers and paths
└── tests/run.sh              offline tests (the unit validator, deploy and rollback)
```

## How it fits together

```
Cloudflare ──443──> Nginx ──unix socket──> site-X-proxy.socket   (always listening)
                     │                        │ first connection starts
                     │ /static/ from disk     ▼
                     │                     site-X-proxy.service  systemd-socket-proxyd, exits when idle
                     │                        │ requires
                     │                        ▼
                     │                     site-X-web.service    gunicorn (1 worker × 4 threads)
                     │                        │ wants                StopWhenUnneeded: stops with the proxy
                     │                        ▼
                     │                     site-X-worker.service db_worker (django-tasks), follows web
timers (always):     site-X-tick     every 5 min  manage.py tick: scheduled publishing, due tasks,
                                                  checks of builds no task follows
                     site-X-verify   nightly      verify_snapshots (one site at a time), then
                                                  deletes task results finished 14+ days ago
```

All periodic work of a site runs in one process, `tick`, so it costs one
Django start-up every 5 minutes. Pages scheduled in Wagtail are published
within that window. Tasks queued while the backend is asleep (snapshot
updates, the debounced build trigger) run in the next tick. A triggered
frontend build is checked every minute by a task until it finishes; asleep,
those checks also wait for the next tick, which checks by itself only the
builds no task follows (for example, after a worker was killed).

Each site has a Linux user, a PostgreSQL role and a database, all with the
site's name (lowercase letters, digits and `_`, starting with a letter, at
most 31 characters).
PostgreSQL only listens on its unix socket and authenticates by peer, so a
site has no database password and can reach only its own database.

On disk (`X` is the site):

| Path | What |
|---|---|
| `/srv/sites/X/releases/<sha>/` | one directory per deployed commit (`backend/`, `ops/`, `packages/` if the repository has it, `backend/.venv`) |
| `/srv/sites/X/current`, `previous` | symlinks to the live and the previous release |
| `/srv/sites/X/repo.git` | bare clone the deploys fetch into |
| `/srv/sites/X/deploys.log` | every release that went live, newest last |
| `/etc/wagtail-sites/env/X.env` | the site's production environment (`root:X`, mode 640: the site reads it, only root changes it; edit with `sudoedit`) |
| `/etc/wagtail-sites/sites/X.conf` | root-owned site settings (domain, certificate, memory, idle timeout) |
| `/etc/ssh/authorized_keys.d/X` | root-owned key that may run `deploy.sh`, nothing else |
| `/usr/local/lib/wagtail-sites/` | the host kit: `deploy.sh`, `install-site-units`, ... |
| `/opt/wagtail-sites/python/` | the Python interpreters (installed by uv, read-only for sites) |

The systemd units are rendered from the templates of the release being
deployed, so a change to `ops/site/templates/systemd/` reaches a site with
its next deploy. The root helper only installs units that pass its allowlist
(own user and group, own paths, no privilege-raising settings, no other
units, every service in the site's slice), so a site repository cannot gain
root through its unit files. It also writes the site's slice,
`/etc/systemd/system/site-X.slice`, whose memory cap (`SITE_MEMORY_MAX` in
`X.conf`) holds for everything the site runs, whatever its units say.

## Setting up a VPS

On a fresh Ubuntu 26.04 LTS server, from a checkout of this repository:

```sh
sudo ops/host/bootstrap.sh
```

It is idempotent: run it again after pulling a newer starter to update the
host kit, uv and Python. Python versions come from `PYTHON_VERSIONS` (default
`3.14`, space-separated). Then:

1. Fill in `/etc/wagtail-sites/backup.env` (an R2 bucket and a token limited
   to it; encryption is recommended) and test it with
   `sudo systemctl start wagtail-sites-backup.service` (its log:
   `sudo journalctl -u wagtail-sites-backup`). Until then the nightly backup
   keeps local dumps only and its unit shows as failed.
2. Check that SSH still works in a second session: the firewall allows SSH on
   the ports `sshd -T` reports, and ports 80/443 only from Cloudflare.

## Adding a site

1. In Cloudflare, create the CMS hostname (for example `cms.example.com`) as a
   proxied record pointing at the VPS, set SSL/TLS to **Full (strict)** and
   create an **Origin CA certificate** for it. Save the certificate and key on
   the VPS in `/etc/ssl/wagtail-sites/` (`bootstrap.sh` creates it, readable
   by root only), the key with mode 600.
2. Create a key pair for GitHub Actions on your workstation:
   `ssh-keygen -t ed25519 -N '' -C 'github-actions deploy' -f deploy_key`.
3. On the VPS, from a checkout of the site's repository (provision reads
   `backend/.env.example`):

   ```sh
   sudo ops/site/provision.sh example_co \
     --domain cms.example.com \
     --repo git@github.com:example/example-co.git \
     --deploy-key deploy_key.pub \
     --tls-cert /etc/ssl/wagtail-sites/example_co.pem \
     --tls-key /etc/ssl/wagtail-sites/example_co.key
   ```

   It is safe to re-run, for example with `--deploy-key` or the certificate
   later. It prints what is left to do, including the GitHub settings.
4. Add the printed read-only key to the repository as a **deploy key**
   (read access only). The VPS fetches the code with it.
5. Fill in the values provision could not know with
   `sudoedit /etc/wagtail-sites/env/X.env` (R2, `FRONTEND_URL`, Cloudflare
   build settings, ...). Production refuses to start while a required value
   is empty or `FRONTEND_URL` is not an `https://` URL.
   Provision generated the secrets; copy the tokens to the frontend as it
   printed. The frontend Worker gets only `HEADLESS_PREVIEW_TOKEN`, which
   opens previews and globals but not the rest of the content API.
6. In the GitHub repository: variables `DEPLOY_HOST` (the VPS),
   `DEPLOY_USER` (the site name) and, if SSH is not on port 22,
   `DEPLOY_PORT`; an environment named `production` with the secrets
   `DEPLOY_SSH_KEY` (the private `deploy_key`) and `DEPLOY_KNOWN_HOSTS` (the
   host key line provision printed, with the host name in front; write
   `[host]:port` for a port other than 22).
7. Deploy (next section), then create the first admin user:

   ```sh
   sudo systemd-run --quiet --wait --pty --uid=X --gid=X --slice=site-X.slice \
     --working-directory=/srv/sites/X/current/backend \
     -p EnvironmentFile=/etc/wagtail-sites/env/X.env \
     /srv/sites/X/current/backend/.venv/bin/python manage.py createsuperuser
   ```

   The same command runs any other management command with the site's
   environment.
8. Sign in to the admin (`https://cms.example.com/admin/`) and, before
   anything else:
   - **Settings › Sites**: edit the default site. Set **Site name** to the
     name visitors know (it is part of every page title and of the
     structured data) and **Hostname** to the public domain, for example
     `www.example.com` with port 443.
   - **Settings › Site status**: set the **production URL**, for example
     `https://www.example.com`. This is allowed while the site is in staging
     and does not make it public. Until it is set, canonical URLs, the
     sitemap and structured data use the Wagtail site's root URL, which is
     `http://localhost` from the initial migration.

## Deploying

Push a tag `v*` or run the **Deploy backend** workflow with a ref. The
workflow connects as the site user with the Actions key; the key's forced
command runs `deploy.sh`, which accepts only `deploy <ref>`, `rollback` and
`status`. By hand, with a key installed for the site:

```sh
ssh X@vps.example.com deploy v1.4.0
ssh X@vps.example.com rollback
ssh X@vps.example.com status
```

A deploy fetches the repository, then for the commit:

1. extracts `backend/`, `ops/` and, if the commit has one, `packages/` (Python
   packages a site keeps in its own repository and installs from a local
   path) into `releases/<sha>`, runs
   `uv sync --locked --no-dev` and precompiles the bytecode of `backend/` and
   `packages/`;
2. runs `check --deploy`, `migrate`, `collectstatic` and `rebuild_snapshots`
   (which triggers a frontend build only if the published content changed);
3. renders and validates the systemd units;
4. switches `current` atomically, installs the units, restarts the backend and
   polls `/healthz` through the site's socket (up to 60 s);
5. records the release in `deploys.log` and runs `rebuild_snapshots` again:
   until the switch the old worker kept running and may have regenerated
   entries that editors changed meanwhile with the old code. This triggers a
   frontend build only if it changed anything;
6. prunes releases beyond `KEEP_RELEASES` (the live and previous ones are
   always kept).

If any step up to the health check fails, the deploy rolls back what it
changed: before the switch nothing is live yet, after it the previous
release, its units and its snapshots come back and are health-checked. If
the second `rebuild_snapshots` fails, the healthy release stays live but the
deploy exits with an error; run `rebuild_snapshots` by hand (the command in
"Adding a site"), or leave it to the nightly `verify_snapshots`. A dropped SSH connection does not
interrupt a deploy; the log is in the journal either way. One deploy per site
runs at a time.

`rollback` swaps `current` and `previous` (running it twice returns to where
you started). Redeploying the live ref applies changed site settings and
restarts the backend without touching the code or the database. Every
activation, rollbacks included, renders the release's units again with the
host's current kit and site settings.

**Migrations are not rolled back.** A rollback runs the previous code against
the migrated database, so every migration must keep working with the code
before it (expand/contract):

- add columns as nullable or with a database default, and tables freely;
- rename or retype in steps: add the new field, write both, backfill, switch
  reads, and drop the old field in a later release;
- remove a field from the code one release before its migration drops the
  column;
- keep data migrations reversible in effect: the previous release must still
  understand the rows they write.

## Day to day

- Logs: `sudo journalctl -u site-X-web -u site-X-worker`, deploys
  `sudo journalctl -t site-X-deploy`, timers `sudo journalctl -u site-X-tick
  -u site-X-verify`. Site users are system users, so their logs are in the
  system journal, which needs `sudo` (or membership of `adm` or
  `systemd-journal`). An idle tick logs nothing but its start and end.
- State: `systemctl list-units 'site-X-*'`, failures across the host:
  `systemctl --failed`.
- After `sudoedit /etc/wagtail-sites/env/X.env`:
  `sudo systemctl try-restart site-X-web` (restarts the worker too; an idle
  site reads the file on its next start).
- Memory limits and the idle timeout live in `/etc/wagtail-sites/sites/X.conf`
  and apply with the next deploy, including a redeploy of the live ref:
  `SITE_MEMORY_MAX` (everything the site runs together, default 1500M),
  `WEB_MEMORY_HIGH/MAX` and `TASK_MEMORY_HIGH/MAX` (per unit, within the
  site's cap) and `IDLE_TIMEOUT` (default 15 minutes). Domain and
  certificate changes apply when `provision.sh` runs again.
- Removing a site: `systemctl disable --now site-X-proxy.socket
  site-X-tick.timer site-X-verify.timer`, then
  `systemctl stop 'site-X-*'`, delete `/etc/systemd/system/site-X-*` and
  `/etc/systemd/system/site-X.slice` and run `systemctl daemon-reload`. Then
  remove its Nginx site, `/etc/ssh/authorized_keys.d/X`,
  `/etc/wagtail-sites/sites/X.conf`, `/etc/wagtail-sites/env/X.env`, the
  database and role, the user and `/srv/sites/X`. Keep the last dump.

## Capacity

Measured on the test host: a running site (web and worker) uses about 250 MB
and a cold start takes a little over a second. Timers cost the same whatever
the traffic. An idle `tick` is one Django start-up, like the `sync_deployments`
run that took 1.3 s of CPU there (on a recent laptop both take 0.7 s);
`verify` takes about 1.4 s a night, plus one more start-up to delete old
task results. That is roughly 16 s of CPU per site and hour, so 50 sites
keep about a fifth of one core busy on average; separate timers for
publishing (2.7 s every 5 minutes) and build checks (1.3 s every 2 minutes)
would keep a whole core busy. Each site's tick fires at its own
fixed offset within the 5 minutes, so the sites do not all start at once.

All backends share `site.slice`, capped at 70% of RAM (pressure from 65%), so
PostgreSQL, Nginx and SSH keep headroom. Inside it each site's slice is
capped at `SITE_MEMORY_MAX`, and each of its units at its own limit.
PostgreSQL is tuned for a 16 GB host in `host/files/postgresql.conf` (400
connections, 20 per site role).

## Backups and restore

`wagtail-sites-backup.timer` runs nightly (02:00 plus a random delay) and
never at the same time as a snapshot verification. It writes
`pg_dump --format=custom` per site database plus the roles (without
passwords) to `/var/backups/wagtail-sites`, keeps `BACKUP_KEEP_DAYS` days
there and copies new files to `BACKUP_REMOTE/<host>/`. The copy never deletes
or overwrites remote files: expire them with a lifecycle rule on the bucket.
Media lives in R2 and is not part of these backups.

To restore site `X` from a dump:

```sh
sudo systemctl stop site-X-proxy.socket site-X-tick.timer site-X-verify.timer
sudo systemctl stop site-X-proxy.service site-X-web.service site-X-worker.service
sudo -u postgres pg_restore --clean --if-exists --no-owner --role=X --exit-on-error \
  -d X /var/backups/wagtail-sites/X/X-<timestamp>.dump
sudo systemctl start site-X-proxy.socket site-X-tick.timer site-X-verify.timer
```

Then run `rebuild_snapshots` with the command from "Adding a site" so the
frontend gets the restored content. If the dump is older than the live
release's migrations, deploy the release that matches the dump first, or run
`migrate`. To fetch a dump from R2, use `rclone copy` with the same remote
(and the crypt passphrase, if you set one) into
`/var/backups/wagtail-sites/X/`, then
`sudo chown -R postgres:postgres /var/backups/wagtail-sites/X`: files
fetched as root belong to root, and the nightly backup, which runs as
postgres, could no longer write that site's dumps.

## Security model, briefly

- Sites are isolated from each other by user: homes are `0750`, each
  database only accepts its own role.
- A site owns everything in its home and could replace any of it with a
  symlink, so nothing privileged acts there on its behalf. Environment files
  live in root-owned `/etc/wagtail-sites/env/` (systemd reads them as root);
  `provision.sh` works in a site's home only as the site; Nginx follows a
  symlink there only to a file of the link's owner.
- A site user can run exactly one command as root, `install-site-units`,
  which installs only that site's validated units. Its SSH key can run only
  `deploy.sh` (no shell, no forwarding, no TTY).
- Every unit runs with a strict sandbox (read-only system, private `/tmp`, no
  capabilities, system-call filter); `systemd-analyze security` rates the
  backend units around 1.5. Every service runs in the site's slice, whose
  memory cap only root sets.
- Only Cloudflare reaches ports 80/443, and Nginx logs the visitor address
  from `CF-Connecting-IP`. Unknown host names get no certificate.

Further hardening worth considering: Cloudflare **Authenticated Origin
Pulls** (Nginx then also rejects requests that do not come from your
Cloudflare zone), and alerting on `systemctl --failed` or on missed backups.

## Updates

- Ubuntu security updates install themselves (unattended-upgrades).
- PostgreSQL comes from the PGDG repository and is upgraded by hand
  (`apt upgrade`), because it restarts the server for every site.
- uv, Python and the host kit: pull the starter and run `bootstrap.sh`
  again. New Python patch releases reach a site at its next restart.
- `deploy.sh` and `install-site-units` are host copies: update them with
  `bootstrap.sh`, not by deploying a site. Upgrade the host before deploying
  sites whose templates need the newer kit.
- The Nginx server block is rendered by `provision.sh`: after an upgrade that
  changes `site/templates/nginx.conf`, run `sudo ops/site/provision.sh X` for
  every site (it keeps the stored settings).

## Testing the kit

`bash ops/tests/run.sh` runs offline as a normal user and covers the unit
validator (every rejection rule) and `deploy.sh` with stand-ins for uv,
systemd and the health check: deploys with and without `packages/`, the
environment file, snapshot rebuilds before and after the switch, every
failure and its rollback, manual rollback, pruning and the forced-command
parsing. CI runs it together with ShellCheck. What needs root, systemd or
Nginx (provisioning, the slice cap, what Nginx serves through symlinks) is
checked by hand on a throwaway Ubuntu 26.04 machine or container.
