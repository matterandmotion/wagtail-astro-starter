# Ops: rules for agents

The root [AGENTS.md](../AGENTS.md) applies; [README.md](README.md) explains
the kit. Specific to `ops/`:

- **Units must pass `install-site-units`.** Site units run as the site's own
  user, touch only the site's paths and use only allowlisted directives. A
  site repository must never be able to gain root through its unit files;
  extend the validator's allowlist only with that in mind, and add a test for
  every new rule to `tests/test-install-site-units.sh`.
- **Templates roll out per site; host copies do not.** Files under
  `site/templates/` reach a site with its next deploy. `deploy.sh`,
  `install-site-units` and everything under `host/` are installed by
  `host/bootstrap.sh`, so a change there needs a note in
  [docs/UPGRADING.md](../docs/UPGRADING.md) telling operators to re-run it.
- **Deploys must stay reversible.** Every new deploy step needs a matching
  rollback path and a case in `tests/test-deploy.sh`.
- **Scripts are idempotent** and safe to re-run; distribution-specific code
  lives in `host/distro/ubuntu.sh`.
- **No secrets in templates or scripts.** A site's secrets live only in
  `/srv/sites/<site>/shared/.env`.
- Bash; executable scripts start with `set -Eeuo pipefail`; everything is
  ShellCheck-clean (CI pins the version).
