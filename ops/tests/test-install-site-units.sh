#!/bin/bash
# host/install-site-units: the shipped unit templates pass validation, and
# units that would gain privileges, make systemd open files as root, leave
# the site's slice or touch other units are rejected. Runs unprivileged
# (--check --site).
# shellcheck source=SCRIPTDIR/testlib.sh
source "$(dirname -- "${BASH_SOURCE[0]}")/testlib.sh"

readonly SITE=demo
readonly HELPER=$OPS/host/install-site-units
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export WS_ETC=$work/etc
# shellcheck source=SCRIPTDIR/../lib/common.sh
source "$OPS/lib/common.sh"
readonly CONF=$WS_ETC/sites/$SITE.conf
mkdir -p -- "${CONF%/*}"
printf 'DOMAIN=cms.example.com\n' >"$CONF"

# Render the templates with the same variables as deploy.sh's render_units.
render() {
  local out=$1 template
  mkdir -p -- "$out"
  for template in "$OPS"/site/templates/systemd/*; do
    ws_render "$template" "$out/site-$SITE-${template##*/}" \
      SITE="$SITE" SITE_ROOT="$WS_SITES_ROOT/$SITE" ENV_FILE="$WS_ENV_DIR/$SITE.env" \
      HTTP_SOCKET="$WS_RUN/$SITE.sock" WEB_GROUP="$WS_WEB_GROUP" \
      NIGHTLY_LOCK="$WS_LOCK_DIR" IDLE_TIMEOUT=15min \
      WEB_MEMORY_HIGH=300M WEB_MEMORY_MAX=400M \
      TASK_MEMORY_HIGH=250M TASK_MEMORY_MAX=350M
  done
}

check() {
  "$HELPER" --check --site "$SITE" "$1"
}

# new_case: copy the good units to a fresh directory, left in $dir.
cases=0
dir=""
new_case() {
  cases=$((cases + 1))
  dir=$work/case$cases
  cp -R -- "$work/good" "$dir"
}

# reject NAME UNIT SECTION LINE TEXT: add LINE to [SECTION] of UNIT and
# expect validation to fail with TEXT in its output.
reject() {
  local name=$1 unit section=$3 line=$4 text=$5
  new_case
  unit=$dir/site-$SITE-$2
  awk -v header="[$section]" -v line="$line" '{ print } $0 == header { print line }' \
    "$unit" >"$unit.new"
  mv -- "$unit.new" "$unit"
  grep -qxF -- "$line" "$unit" || {
    fail "rejects $name (test setup: $2 has no [$section])"
    return
  }
  expect_fail "rejects $name" "$text" check "$dir"
}

render "$work/good"
expect_ok "accepts the shipped templates" check "$work/good"

# Running as someone else or gaining privileges.
reject "another user" web.service Service "User=root" "User=root is not allowed"
reject "another group" web.service Service "Group=sudo" "Group=sudo is not allowed"
reject "supplementary groups" web.service Service "SupplementaryGroups=sudo" "SupplementaryGroups= is not allowed"
reject "dynamic users" web.service Service "DynamicUser=yes" "DynamicUser= is not allowed"
reject "PAM sessions" web.service Service "PAMName=login" "PAMName= is not allowed"
reject "privileged ExecStartPre (+)" web.service Service "ExecStartPre=+/bin/sh -c id" "is not allowed"
reject "privileged ExecStart (!)" worker.service Service "ExecStartPost=-!/bin/true" "is not allowed"
reject "ambient capabilities" web.service Service "AmbientCapabilities=CAP_NET_ADMIN" "AmbientCapabilities= is not allowed"
reject "negative nice" web.service Service "Nice=-10" "Nice=-10 is not allowed"
reject "real-time I/O" web.service Service "IOSchedulingClass=realtime" "is not allowed"

# Files that systemd itself (root) would open or create.
reject "an environment file in the site's own tree" web.service Service \
  "EnvironmentFile=$WS_SITES_ROOT/$SITE/shared/.env" "is not allowed"
reject "another site's environment file" web.service Service \
  "EnvironmentFile=$WS_ENV_DIR/other.env" "is not allowed"
reject "host secrets as environment" worker.service Service \
  "EnvironmentFile=-$WS_ETC/backup.env" "is not allowed"
reject "credentials" web.service Service "LoadCredential=x:/etc/shadow" "LoadCredential= is not allowed"
reject "output to a file" web.service Service "StandardOutput=file:/etc/cron.d/x" "is not allowed"
reject "input from a file" web.service Service "StandardInput=file:/etc/shadow" "is not allowed"
reject "foreign RuntimeDirectory" web.service Service "RuntimeDirectory=postgresql" "is not allowed"
reject "StateDirectory" web.service Service "StateDirectory=ssh" "StateDirectory= is not allowed"
reject "bind mounts" web.service Service "BindPaths=/etc:/srv" "BindPaths= is not allowed"
reject "escaping WorkingDirectory" web.service Service \
  "WorkingDirectory=$WS_SITES_ROOT/$SITE/../other" "is not allowed"
reject "another slice" web.service Service "Slice=system.slice" "is not allowed"

# Resources: only the per-unit memory knobs, inside the site's slice.
reject "uncapped tasks" web.service Service "TasksMax=infinity" "TasksMax= is not allowed"
reject "CPU weight" worker.service Service "CPUWeight=10000" "CPUWeight= is not allowed"
reject "swap limits" tick.service Service "MemorySwapMax=infinity" "MemorySwapMax= is not allowed"
reject "malformed memory limits" web.service Service "MemoryMax=all" "MemoryMax=all is not allowed"
reject "special files on sockets" proxy.socket Socket "ListenSpecial=/dev/mem" "ListenSpecial= is not allowed"
reject "TCP sockets" proxy.socket Socket "ListenStream=0.0.0.0:2222" "is not allowed"
reject "socket symlinks" proxy.socket Socket "Symlinks=/etc/profile.d/x.sh" "Symlinks= is not allowed"
reject "socket commands (run as root)" proxy.socket Socket "ExecStartPre=/bin/true" "ExecStartPre= is not allowed"
reject "a root-owned socket" proxy.socket Socket "SocketUser=root" "is not allowed"

# Touching units that are not the site's own.
reject "aliases" proxy.socket Install "Alias=sshd.service" "Alias= is not allowed"
reject "other sites' units" web.service Unit "Requires=site-other-web.service" "is not allowed"
reject "unknown system units" web.service Unit "Wants=reboot.target" "is not allowed"
reject "ordering before system units" web.service Unit "Before=postgresql.service" "is not allowed"
reject "conflicts" web.service Unit "Conflicts=nginx.service" "Conflicts= is not allowed"
reject "failure actions" web.service Unit "FailureAction=reboot" "FailureAction= is not allowed"
reject "OnFailure hooks" web.service Unit "OnFailure=poweroff.target" "OnFailure= is not allowed"
reject "timers for other units" tick.timer Timer "Unit=site-other-web.service" "is not allowed"
reject "required-by system targets" tick.timer Install "RequiredBy=multi-user.target" "RequiredBy= is not allowed"
reject "lower-case keys" web.service Service "user=root" "user= is not allowed"
reject "unknown sections" web.service Unit "[X-Evil]" "section [X-Evil] is not allowed"

new_case
mv -- "$dir/site-$SITE-web.service" "$dir/site-other-web.service"
expect_fail "rejects another site's unit name" "unit names must look like" check "$dir"

new_case
ln -s /etc/hostname "$dir/site-$SITE-extra.service"
expect_fail "rejects symlinks" "not a regular file" check "$dir"

new_case
grep -v '^User=' "$work/good/site-$SITE-web.service" >"$dir/site-$SITE-web.service"
expect_fail "requires User= in services" "must set User=$SITE" check "$dir"

new_case
grep -v '^Slice=' "$work/good/site-$SITE-proxy.service" >"$dir/site-$SITE-proxy.service"
expect_fail "requires the site's slice in services" "must set Slice=site-$SITE.slice" check "$dir"

new_case
printf '[Service]\nUser=%s\nGroup=%s\nSlice=site-%s.slice\nMemoryMax=infinity\nExecStart=/bin/true\n' \
  "$SITE" "$SITE" "$SITE" >"$dir/site-$SITE-extra.service"
expect_ok "accepts any memory limit inside the site's slice" check "$dir"

cp -- "$CONF" "$work/conf.saved"
printf 'SITE_MEMORY_MAX=lots\n' >>"$CONF"
expect_fail "rejects an invalid SITE_MEMORY_MAX" "SITE_MEMORY_MAX in $CONF must look like" check "$work/good"
rm -f -- "$CONF"
expect_fail "requires the site config" "cannot read $CONF" check "$work/good"
mv -- "$work/conf.saved" "$CONF"

new_case
printf '[Unit]\nDescription=bell\a\n' >"$dir/site-$SITE-extra.service"
expect_fail "rejects control characters" "control characters" check "$dir"

new_case
printf '[Service]\nUser=%s\nGroup=%s\nExecStart=/bin/true \\\n# x\n' "$SITE" "$SITE" \
  >"$dir/site-$SITE-extra.service"
expect_fail "rejects comments inside continued lines" "comment inside a continued line" check "$dir"

mkdir -p -- "$work/empty"
expect_fail "rejects an empty directory" "no unit files" check "$work/empty"
expect_fail "rejects invalid site names" "invalid site name" \
  "$HELPER" --check --site Bad-Name "$work/good"
if ((EUID != 0)); then
  expect_fail "refuses to install without root" "installing units needs root" \
    "$HELPER" --site "$SITE" "$work/good"
fi

finish
