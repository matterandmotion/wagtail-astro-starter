#!/bin/bash
# site/deploy.sh end to end, unprivileged, with stand-ins for uv, manage.py,
# sudo (which still runs the real unit validator), curl and the journal:
# releases and links, local packages, the environment file, snapshot
# rebuilds before and after the switch, every failure path and its rollback,
# manual rollback, pruning, and parsing of the SSH forced command.
# shellcheck source=SCRIPTDIR/testlib.sh
source "$(dirname -- "${BASH_SOURCE[0]}")/testlib.sh"

SITE=$(id -un)
if ((EUID == 0)) || [[ ! $SITE =~ ^[a-z][a-z0-9_]{0,30}$ ]]; then
  printf 'skip  deploy tests need an unprivileged user with a site-like name\n'
  exit 0
fi

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export WS_SITES_ROOT=$work/srv WS_ETC=$work/etc WS_LIB=$OPS
export STUB_LOG=$work/calls.log STUB_FAIL=$work/fail
export STUB_SITE_ROOT=$WS_SITES_ROOT/$SITE
site_root=$STUB_SITE_ROOT
env_file=$WS_ETC/env/$SITE.env
stubs=$work/stubs
origin=$work/origin

# --- host and site layout (what bootstrap.sh and provision.sh create) -----

mkdir -p -- "$stubs" "$STUB_FAIL" "$site_root/releases" "$WS_ETC/sites" "${env_file%/*}"
git init --quiet --bare "$site_root/repo.git"
printf 'SECRET_KEY=test\n' >"$env_file"
cat >"$WS_ETC/sites/$SITE.conf" <<EOF
REPO_URL=$origin
DOMAIN=cms.example.com
KEEP_RELEASES=2
EOF

# --- stand-ins ------------------------------------------------------------

# A step fails when STUB_FAIL/<step> exists and is empty or names the release,
# or when STUB_FAIL/<step>.live names the release and it is live.
cat >"$stubs/uv" <<EOF
#!/bin/bash
# uv sync: make a venv whose python records bytecode compilation and
# management commands. Like uv, fail if a path source is not in the release.
[[ \$1 == sync ]] || exit 1
for source in \$(sed -n 's/.*path = "\([^"]*\)".*/\1/p' pyproject.toml 2>/dev/null); do
  [[ -d \$source ]] || { echo "error: Distribution not found at: \$source" >&2; exit 2; }
done
mkdir -p .venv/bin
cat >.venv/bin/python <<'PY'
#!/bin/bash
release=\$(basename "\$(cd "\$(dirname "\$0")/../../.." && pwd)")
if [[ \$1 == -m ]]; then
  dirs=()
  for arg in "\$@"; do [[ -d \$arg ]] && dirs+=("\$(basename "\$arg")"); done
  printf 'compile %s %s\n' "\$release" "\${dirs[*]}" >>"$STUB_LOG"
  exit 0
fi
printf 'manage %s %s\n' "\$release" "\$2" >>"$STUB_LOG"
# Like the backend, refuse to run without the site's environment.
[[ \$SECRET_KEY == test ]] || { echo "error: SECRET_KEY is not set" >&2; exit 1; }
f="$STUB_FAIL/\$2"
if [[ -e \$f ]] && { [[ ! -s \$f ]] || [[ \$(<"\$f") == "\$release" ]]; }; then exit 1; fi
f="$STUB_FAIL/\$2.live"
live=\$(basename "\$(readlink "$STUB_SITE_ROOT/current")")
if [[ -e \$f && \$(<"\$f") == "\$release" && \$live == "\$release" ]]; then exit 1; fi
PY
chmod +x .venv/bin/python
EOF

cat >"$stubs/sudo" <<'EOF'
#!/bin/bash
# sudo -n HELPER [--check] DIR: run the real validator, record the call.
[[ $1 == -n ]] && shift
helper=$1
shift
mode=install
[[ $1 == --check ]] && mode=check && shift
"$helper" --check --site "$(id -un)" "$1" >&2 || exit 1
release=$(basename "$(dirname "$(dirname "$1")")")
printf 'units-%s %s\n' "$mode" "$release" >>"$STUB_LOG"
EOF

cat >"$stubs/curl" <<'EOF'
#!/bin/bash
# The health check: healthy unless STUB_FAIL/health names the live release.
live=$(basename "$(readlink "$STUB_SITE_ROOT/current")")
printf 'health %s\n' "$live" >>"$STUB_LOG"
[[ -e $STUB_FAIL/health && $(<"$STUB_FAIL/health") == "$live" ]] && exit 22
printf '{"ok": true}'
EOF

printf '#!/bin/bash\ncat >/dev/null\n' >"$stubs/systemd-cat"
printf '#!/bin/bash\n' >"$stubs/sleep"
chmod +x "$stubs"/*

# --- the site repository ----------------------------------------------------

git init --quiet -b main "$origin"
mkdir -p -- "$origin/backend"
cp -R -- "$OPS" "$origin/ops"
gitc() {
  git -C "$origin" -c user.name=test -c user.email=test@example.com "$@"
}
commit() {
  printf '%s\n' "$1" >"$origin/backend/version.txt"
  gitc add -A
  gitc commit --quiet -m "$1"
  gitc tag "$1"
  gitc rev-parse HEAD
}
v1=$(commit v1)
# From v2 on, the backend installs a package from packages/ (a uv path source).
mkdir -p -- "$origin/packages/demo"
printf 'VALUE = 1\n' >"$origin/packages/demo/demo.py"
printf '[tool.uv.sources]\ndemo = { path = "../packages/demo", editable = true }\n' \
  >"$origin/backend/pyproject.toml"
v2=$(commit v2)
v3=$(commit v3)
v4=$(commit v4)
gitc checkout --quiet -b unsafe
awk '{ print } $0 == "[Service]" { print "SupplementaryGroups=sudo" }' \
  "$origin/ops/site/templates/systemd/web.service" >"$work/web.service"
mv -- "$work/web.service" "$origin/ops/site/templates/systemd/web.service"
unsafe=$(commit unsafe)
gitc checkout --quiet main

# --- helpers ----------------------------------------------------------------

deploy() {
  PATH="$stubs:$PATH" "$OPS/site/deploy.sh" "$@"
}
link() {
  local target
  target=$(readlink "$site_root/$1") || return 0
  basename "$target"
}
logged() {
  grep -qxF -- "$1" "$STUB_LOG"
}
expect_logged() {
  if logged "$2"; then pass "$1"; else fail "$1 (no \"$2\" in the call log)"; fi
}
expect_not_logged() {
  if logged "$2"; then fail "$1 (\"$2\" in the call log)"; else pass "$1"; fi
}
reset() {
  : >"$STUB_LOG"
  rm -f -- "${STUB_FAIL:?}"/*
}

# --- scenarios --------------------------------------------------------------

reset
expect_ok "first deploy succeeds" deploy v1
expect_eq "first deploy is live" "$v1" "$(link current)"
expect_eq "first deploy has no previous release" "" "$(link previous)"
for step in check migrate collectstatic rebuild_snapshots; do
  expect_logged "first deploy runs $step" "manage $v1 $step"
done
expect_logged "first deploy precompiles the backend" "compile $v1 backend"
expect_eq "a commit without packages/ deploys without it" no \
  "$([[ -e $site_root/releases/$v1/packages ]] && echo yes || echo no)"
expect_logged "first deploy validates its units" "units-check $v1"
expect_logged "first deploy installs its units" "units-install $v1"
expect_logged "first deploy is health-checked" "health $v1"
expect_eq "first deploy rebuilds snapshots before and after the switch" 2 \
  "$(grep -cxF -- "manage $v1 rebuild_snapshots" "$STUB_LOG")"
expect_eq "the second snapshot rebuild runs after the health check" \
  "health $v1|manage $v1 rebuild_snapshots" "$(tail -n 2 -- "$STUB_LOG" | paste -sd '|' -)"
expect_ok "units read the root-owned environment file" \
  grep -qxF -- "EnvironmentFile=$env_file" "$site_root/releases/$v1/.deploy/units/site-$SITE-web.service"

reset
mv -- "$env_file" "$work/env.saved"
expect_fail "a missing environment file fails the deploy" "$env_file is missing" deploy v2
expect_eq "a missing environment file changes nothing" "$v1" "$(link current)"
mv -- "$work/env.saved" "$env_file"

reset
printf '%s' "$v2" >"$STUB_FAIL/health"
expect_fail "unhealthy release fails the deploy" "the new release is not healthy" deploy v2
expect_eq "unhealthy release is rolled back" "$v1" "$(link current)"
expect_eq "rollback restores the previous link" "" "$(link previous)"
expect_logged "rollback reinstalls the old units" "units-install $v1"
expect_logged "rollback rebuilds snapshots with the old code" "manage $v1 rebuild_snapshots"
expect_eq "failed release is removed" no "$([[ -d $site_root/releases/$v2 ]] && echo yes || echo no)"
expect_eq "an unhealthy release does not rebuild snapshots after the switch" 1 \
  "$(grep -cxF -- "manage $v2 rebuild_snapshots" "$STUB_LOG")"

reset
: >"$STUB_FAIL/migrate"
expect_fail "failed migration fails the deploy" "deploy failed" deploy v2
expect_eq "failed migration keeps the live release" "$v1" "$(link current)"
expect_not_logged "failed migration installs no units" "units-install $v2"
expect_not_logged "failed migration leaves snapshots alone" "manage $v1 rebuild_snapshots"

reset
printf '%s' "$v2" >"$STUB_FAIL/rebuild_snapshots"
expect_fail "failed snapshot rebuild fails the deploy" "deploy failed" deploy v2
expect_eq "failed snapshot rebuild keeps the live release" "$v1" "$(link current)"
expect_logged "failed snapshot rebuild restores snapshots" "manage $v1 rebuild_snapshots"

reset
expect_fail "units that fail validation fail the deploy" "SupplementaryGroups= is not allowed" deploy unsafe
expect_eq "invalid units keep the live release" "$v1" "$(link current)"
expect_not_logged "invalid units are never installed" "units-install $unsafe"
expect_logged "invalid units restore snapshots" "manage $v1 rebuild_snapshots"

reset
expect_ok "second deploy succeeds" deploy v2
expect_eq "second deploy is live" "$v2" "$(link current)"
expect_eq "second deploy keeps the first as previous" "$v1" "$(link previous)"
expect_ok "a commit with packages/ deploys it for uv" test -f "$site_root/releases/$v2/packages/demo/demo.py"
expect_logged "packages/ is precompiled with the backend" "compile $v2 backend packages"

reset
printf 'IDLE_TIMEOUT=5min\n' >>"$WS_ETC/sites/$SITE.conf"
expect_ok "redeploying the live release succeeds" deploy v2
expect_logged "redeploy validates units" "units-check $v2"
expect_logged "redeploy reinstalls units" "units-install $v2"
expect_not_logged "redeploy does not migrate" "manage $v2 migrate"
expect_ok "redeploy applies changed site settings" \
  grep -q -- '--exit-idle-time=5min' "$site_root/releases/$v2/.deploy/units/site-$SITE-proxy.service"

reset
expect_ok "rollback succeeds" deploy rollback
expect_eq "rollback makes the previous release live" "$v1" "$(link current)"
expect_eq "rollback keeps the release it left as previous" "$v2" "$(link previous)"
expect_logged "rollback rebuilds snapshots" "manage $v1 rebuild_snapshots"
expect_ok "rollback renders the units with the current site settings" \
  grep -q -- '--exit-idle-time=5min' "$site_root/releases/$v1/.deploy/units/site-$SITE-proxy.service"
expect_ok "rolling back again succeeds" deploy rollback
expect_eq "rolling back twice returns to the newer release" "$v2" "$(link current)"

reset
deploy v3 >/dev/null 2>&1 && deploy v4 >/dev/null 2>&1
expect_eq "deploys v3 and v4" "$v4 $v3" "$(link current) $(link previous)"
expect_eq "keeps KEEP_RELEASES releases" "2" "$(find "$site_root/releases" -mindepth 1 -maxdepth 1 | wc -l | tr -d ' ')"

reset
expect_ok "reads the ref from SSH_ORIGINAL_COMMAND" env SSH_ORIGINAL_COMMAND="deploy v3" \
  PATH="$stubs:$PATH" "$OPS/site/deploy.sh"
expect_eq "forced-command deploy is live" "$v3" "$(link current)"
expect_fail "rejects extra words from SSH" "usage" env SSH_ORIGINAL_COMMAND='v1; rm -rf /' \
  PATH="$stubs:$PATH" "$OPS/site/deploy.sh"
expect_fail "rejects path-like refs" "invalid ref" deploy ../v1
expect_fail "rejects unknown refs" "unknown ref" deploy no-such-tag
expect_output "status shows the live release" "live:     $v3" deploy status

reset
printf '%s' "$v4" >"$STUB_FAIL/rebuild_snapshots.live"
expect_fail "a failed snapshot rebuild after going live fails the deploy" \
  "$v4 is live, but rebuilding its snapshots failed" deploy v4
expect_eq "a failed snapshot rebuild after going live keeps the release" "$v4" "$(link current)"
expect_not_logged "a failed snapshot rebuild after going live does not roll back" "units-install $v3"
expect_ok "a failed snapshot rebuild after going live records the release" \
  grep -q -- " $v4 v4\$" "$site_root/deploys.log"

finish
