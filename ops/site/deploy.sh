#!/bin/bash
# deploy.sh: deploy this site's backend from its git repository.
#
#   deploy.sh [deploy] <ref>  build releases/<sha>, migrate, switch, restart
#   deploy.sh rollback        switch back to the previous release
#   deploy.sh status          show the live and previous releases
#
# Runs as the site user. GitHub Actions reaches it through the SSH forced
# command that provision.sh installs: the client's command line arrives in
# SSH_ORIGINAL_COMMAND and is parsed here, never executed. The host copy lives
# in /usr/local/lib/wagtail-sites (installed by bootstrap.sh); the systemd
# units come from the release being deployed. See ops/README.md.
set -Eeuo pipefail
shopt -s inherit_errexit
umask 0027

here=$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")
# shellcheck source=SCRIPTDIR/../lib/common.sh
source "$here/../lib/common.sh"

readonly REF_RE='^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$'
readonly SHA_RE='^[0-9a-f]{40}([0-9a-f]{24})?$'
readonly HEALTH_ATTEMPTS=30
readonly HEALTH_INTERVAL=2

SITE=$(id -un)
ws_valid_site "$SITE" || ws_die "deploy.sh must run as a site user, not $SITE"
readonly SITE
readonly SITE_ROOT=$WS_SITES_ROOT/$SITE
readonly RELEASES=$SITE_ROOT/releases
readonly REPO=$SITE_ROOT/repo.git
# Root-owned; the site may read it, never change it (see common.sh).
readonly ENV_FILE=$WS_ENV_DIR/$SITE.env
# One line per release that went live: "<UTC time> <sha> <ref or rollback>".
readonly DEPLOY_LOG=$SITE_ROOT/deploys.log

# Set by load_config.
REPO_URL="" DOMAIN="" KEEP_RELEASES="" IDLE_TIMEOUT=""
WEB_MEMORY_HIGH="" WEB_MEMORY_MAX="" TASK_MEMORY_HIGH="" TASK_MEMORY_MAX=""
SERVICE_ENV=()

# Deploy progress, read by on_exit to decide what to undo.
STAGE=idle
OLD_RELEASE=""
OLD_PREVIOUS=""
NEW_RELEASE=""

usage() {
  cat >&2 <<'EOF'
usage: deploy.sh [deploy] <ref>   build, migrate, switch and restart
       deploy.sh rollback         switch back to the previous release
       deploy.sh status           show the live and previous releases
EOF
  exit 2
}

# --- configuration --------------------------------------------------------

load_config() {
  local -A conf=() service=()
  local key
  ws_load_kv "$WS_ETC/sites/$SITE.conf" conf
  REPO_URL=${conf[REPO_URL]-}
  DOMAIN=${conf[DOMAIN]-}
  KEEP_RELEASES=${conf[KEEP_RELEASES]:-5}
  IDLE_TIMEOUT=${conf[IDLE_TIMEOUT]:-15min}
  WEB_MEMORY_HIGH=${conf[WEB_MEMORY_HIGH]:-300M}
  WEB_MEMORY_MAX=${conf[WEB_MEMORY_MAX]:-400M}
  TASK_MEMORY_HIGH=${conf[TASK_MEMORY_HIGH]:-250M}
  TASK_MEMORY_MAX=${conf[TASK_MEMORY_MAX]:-350M}

  [[ -n $REPO_URL ]] || ws_die "REPO_URL is not set in $WS_ETC/sites/$SITE.conf"
  [[ $DOMAIN =~ ^[a-z0-9.-]+$ ]] || ws_die "DOMAIN is missing or invalid in $WS_ETC/sites/$SITE.conf"
  if [[ ! $KEEP_RELEASES =~ ^[0-9]+$ ]] || ((KEEP_RELEASES < 2)); then
    ws_die "KEEP_RELEASES must be a number >= 2"
  fi
  [[ $IDLE_TIMEOUT =~ ^[0-9]+(s|min|h)$ ]] || ws_die "IDLE_TIMEOUT must look like 15min"
  for key in WEB_MEMORY_HIGH WEB_MEMORY_MAX TASK_MEMORY_HIGH TASK_MEMORY_MAX; do
    [[ ${!key} =~ $WS_MEMORY_RE ]] || ws_die "$key must look like 300M"
  done

  # Management commands get the same environment as the systemd services:
  # WORK_ENV first, then the env file (which wins, as with EnvironmentFile=).
  [[ -f $ENV_FILE ]] || ws_die "$ENV_FILE is missing (see provision.sh)"
  ws_load_kv "$ENV_FILE" service
  SERVICE_ENV=(
    PATH=/usr/local/bin:/usr/bin:/bin
    HOME="$SITE_ROOT"
    LANG=C.UTF-8
    WORK_ENV=production
  )
  for key in "${!service[@]}"; do
    SERVICE_ENV+=("$key=${service[$key]}")
  done
}

# --- helpers --------------------------------------------------------------

release_of() {
  local target
  target=$(readlink -- "$SITE_ROOT/$1" 2>/dev/null) || return 0
  printf '%s\n' "${target##*/}"
}

# Run a management command of a release with the service environment.
manage() {
  local release=$1
  shift
  ws_log "manage.py $*"
  (cd "$RELEASES/$release/backend" && env -i "${SERVICE_ENV[@]}" .venv/bin/python manage.py "$@")
}

units() {
  sudo -n "$WS_LIB/host/install-site-units" "$@"
}

# Point a link (current/previous) at a release, atomically: a new symlink is
# renamed over the old one, so readers never see it missing.
set_link() {
  local link=$1 release=$2
  if [[ -z $release ]]; then
    rm -f -- "${SITE_ROOT:?}/$link"
    return
  fi
  ln -sfn -- "releases/$release" "$SITE_ROOT/.$link.tmp"
  mv -T -- "$SITE_ROOT/.$link.tmp" "$SITE_ROOT/$link"
}

health_check() {
  local attempt body
  ws_log "health check: https://$DOMAIN/healthz through $WS_RUN/$SITE.sock"
  for ((attempt = 1; attempt <= HEALTH_ATTEMPTS; attempt++)); do
    if body=$(curl --silent --fail --max-time 10 \
      --unix-socket "$WS_RUN/$SITE.sock" \
      --header "X-Forwarded-Proto: https" \
      "http://$DOMAIN/healthz" 2>/dev/null) &&
      [[ $body =~ \"ok\"[[:space:]]*:[[:space:]]*true ]]; then
      ws_log "healthy after $attempt attempt(s)"
      return 0
    fi
    sleep "$HEALTH_INTERVAL"
  done
  ws_warn "no healthy answer after $((HEALTH_ATTEMPTS * HEALTH_INTERVAL))s"
  return 1
}

render_units() {
  local release=$1 template out=$RELEASES/$1/.deploy/units
  rm -rf -- "$out"
  mkdir -p -- "$out"
  for template in "$RELEASES/$release"/ops/site/templates/systemd/*; do
    ws_render "$template" "$out/site-$SITE-${template##*/}" \
      SITE="$SITE" \
      SITE_ROOT="$SITE_ROOT" \
      ENV_FILE="$ENV_FILE" \
      HTTP_SOCKET="$WS_RUN/$SITE.sock" \
      WEB_GROUP="$WS_WEB_GROUP" \
      NIGHTLY_LOCK="$WS_LOCK_DIR" \
      IDLE_TIMEOUT="$IDLE_TIMEOUT" \
      WEB_MEMORY_HIGH="$WEB_MEMORY_HIGH" \
      WEB_MEMORY_MAX="$WEB_MEMORY_MAX" \
      TASK_MEMORY_HIGH="$TASK_MEMORY_HIGH" \
      TASK_MEMORY_MAX="$TASK_MEMORY_MAX"
  done
}

# Render a release's units with this host's kit and the current site
# settings, and validate them. Every activation, rollbacks included, does
# this first: the installed units always match the site config and the
# validator of today, not those of the day the release was first deployed.
prepare_units() {
  render_units "$1"
  units --check "$RELEASES/$1/.deploy/units"
}

# Install the release's units (restarting what runs) and make it live.
activate() {
  local release=$1 previous=$2
  set_link current "$release"
  set_link previous "$previous"
  units "$RELEASES/$release/.deploy/units"
}

build_release() {
  local sha=$1 tmp=$RELEASES/.tmp-$1 dir
  local -a paths=(backend ops) python=()
  rm -rf -- "$tmp" "${RELEASES:?}/$sha"
  mkdir -p -- "$tmp"
  # packages/ holds Python packages the backend installs from a local path
  # (uv sources), such as wagtail-headless-seo before it is on PyPI. A
  # repository without it deploys the same way.
  if git --git-dir="$REPO" cat-file -e "$sha:packages" 2>/dev/null; then
    paths+=(packages)
  fi
  ws_log "extracting $sha (${paths[*]})"
  git --git-dir="$REPO" archive --format=tar "$sha" -- "${paths[@]}" | tar -x -f - -C "$tmp"
  mv -T -- "$tmp" "$RELEASES/$sha"

  ws_log "installing dependencies"
  # Interpreters come from the host's shared uv-managed install; a deploy
  # never downloads one, so a missing Python fails here, loudly.
  (cd "$RELEASES/$sha/backend" &&
    env UV_PYTHON_INSTALL_DIR="$WS_PYTHON_DIR" UV_PYTHON_DOWNLOADS=never \
      UV_PYTHON_PREFERENCE=only-managed UV_COMPILE_BYTECODE=1 UV_NO_PROGRESS=1 \
      uv sync --locked --no-dev)
  # Services run on a read-only filesystem; compile the project's own modules
  # and the local packages (installed editable, so uv leaves them alone) now
  # so cold starts do not recompile them every time.
  for dir in backend packages; do
    [[ ! -d $RELEASES/$sha/$dir ]] || python+=("$RELEASES/$sha/$dir")
  done
  "$RELEASES/$sha/backend/.venv/bin/python" -m compileall -q -x '/\.venv/' \
    "${python[@]}" >/dev/null
}

record_live() {
  printf '%s %s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2" >>"$DEPLOY_LOG"
}

# Release directories, most recently live first; ones that never went live
# come last.
releases_by_recency() {
  local -A seen=()
  local sha dir
  if [[ -f $DEPLOY_LOG ]]; then
    while read -r _ sha _; do
      [[ -z ${seen[$sha]-} && -d $RELEASES/$sha ]] || continue
      seen[$sha]=1
      printf '%s\n' "$sha"
    done < <(tac -- "$DEPLOY_LOG")
  fi
  for dir in "$RELEASES"/*/; do
    sha=${dir%/}
    sha=${sha##*/}
    [[ $sha =~ $SHA_RE && -z ${seen[$sha]-} ]] && printf '%s\n' "$sha"
  done
  return 0
}

# Keep the KEEP_RELEASES most recently live releases, and always the live
# and previous ones.
prune_releases() {
  local current previous sha n=0
  current=$(release_of current)
  previous=$(release_of previous)
  while read -r sha; do
    n=$((n + 1))
    [[ $sha == "$current" || $sha == "$previous" ]] && continue
    ((n > KEEP_RELEASES)) && rm -rf -- "${RELEASES:?}/$sha"
  done < <(releases_by_recency)
  rm -rf -- "$RELEASES"/.tmp-*
}

# --- failure handling -----------------------------------------------------

# Undo a failed deploy as far as it got. Migrations are never reversed
# (they must be backward compatible); snapshots are rebuilt by the old code.
on_exit() {
  local rc=$?
  ((rc != 0)) || return 0
  set +e
  case $STAGE in
    live)
      ws_warn "deployed, but a step after going live failed (exit $rc)"
      exit "$rc"
      ;;
    switched)
      if [[ -n $OLD_RELEASE ]]; then
        ws_log "rolling back to $OLD_RELEASE"
        # A subshell: ws_die inside it must not end the rollback.
        (prepare_units "$OLD_RELEASE") || ws_warn "could not render the old units"
        activate "$OLD_RELEASE" "$OLD_PREVIOUS" || ws_warn "could not reinstall the old units"
        manage "$OLD_RELEASE" rebuild_snapshots || ws_warn "could not rebuild snapshots"
        if health_check; then
          ws_log "rolled back: $OLD_RELEASE is live again"
        else
          ws_warn "rolled back to $OLD_RELEASE, but it is not healthy either"
        fi
      else
        ws_warn "first deploy failed after going live; nothing to roll back to"
        NEW_RELEASE=""
      fi
      ;;
    snapshots)
      if [[ -n $OLD_RELEASE ]]; then
        manage "$OLD_RELEASE" rebuild_snapshots || ws_warn "could not rebuild snapshots"
      fi
      ;;
  esac
  if [[ -n $NEW_RELEASE && $NEW_RELEASE != "$OLD_RELEASE" && $NEW_RELEASE != "$OLD_PREVIOUS" ]]; then
    rm -rf -- "${RELEASES:?}/$NEW_RELEASE"
  fi
  ws_warn "deploy failed (exit $rc)"
  exit "$rc"
}

# --- commands -------------------------------------------------------------

deploy() {
  local ref=$1 sha
  [[ $ref =~ $REF_RE && $ref != *..* ]] || ws_die "invalid ref: $ref"

  ws_log "fetching $REPO_URL"
  git --git-dir="$REPO" fetch --quiet --prune --no-tags "$REPO_URL" \
    '+refs/heads/*:refs/heads/*' '+refs/tags/*:refs/tags/*'
  sha=$(git --git-dir="$REPO" rev-parse --verify --quiet "$ref^{commit}") ||
    ws_die "unknown ref: $ref"
  OLD_RELEASE=$(release_of current)
  OLD_PREVIOUS=$(release_of previous)
  ws_log "deploying $ref ($sha) to $SITE"

  # Redeploying the live release applies changed site settings (memory,
  # idle timeout) and restarts it; the code and database stay as they are.
  if [[ $sha == "$OLD_RELEASE" ]]; then
    ws_log "$sha is already live; rendering its units again and restarting"
    prepare_units "$sha"
    activate "$sha" "$OLD_PREVIOUS"
    health_check || ws_die "the live release is not healthy"
    record_live "$sha" "$ref"
    return
  fi

  if [[ $sha == "$OLD_PREVIOUS" && -d $RELEASES/$sha/.deploy ]]; then
    ws_log "reusing the previous release directory"
  else
    NEW_RELEASE=$sha
    build_release "$sha"
  fi

  STAGE=build
  manage "$sha" check --deploy
  manage "$sha" migrate --noinput
  manage "$sha" collectstatic --noinput
  # Also proves the new serializers on every entry before going live.
  STAGE=snapshots
  manage "$sha" rebuild_snapshots
  prepare_units "$sha"

  STAGE=switched
  activate "$sha" "$OLD_RELEASE"
  health_check || ws_die "the new release is not healthy"
  STAGE=live
  record_live "$sha" "$ref"

  # Until the switch, the old worker kept serving editors and may have
  # regenerated snapshots with the old serializers. Only the new code runs
  # now, so rebuild once more (this triggers a frontend build only if it
  # changed anything). A failure here does not roll back a healthy release,
  # but fails the deploy so that it shows.
  manage "$sha" rebuild_snapshots ||
    ws_die "$sha is live, but rebuilding its snapshots failed: run rebuild_snapshots by hand (ops/README.md)"
  prune_releases
  ws_log "deployed $sha"
}

rollback() {
  local current previous
  current=$(release_of current)
  previous=$(release_of previous)
  [[ -n $previous && -d $RELEASES/$previous/.deploy ]] ||
    ws_die "there is no previous release to roll back to"

  ws_log "rolling back from ${current:-nothing} to $previous"
  prepare_units "$previous"
  activate "$previous" "$current"
  manage "$previous" rebuild_snapshots
  health_check || ws_die "the previous release is not healthy"
  record_live "$previous" rollback
  ws_log "rolled back: $previous is live (run rollback again to undo)"
}

status() {
  printf 'live:     %s\nprevious: %s\n' "$(release_of current)" "$(release_of previous)"
  if [[ -f $DEPLOY_LOG ]]; then
    printf 'recent:\n'
    tail -n 10 -- "$DEPLOY_LOG" | sed 's/^/  /'
  fi
}

main() {
  local -a args=("$@")
  if ((${#args[@]} == 0)) && [[ -n ${SSH_ORIGINAL_COMMAND-} ]]; then
    read -r -a args <<<"$SSH_ORIGINAL_COMMAND"
  fi
  [[ ${args[0]-} != deploy ]] || args=("${args[@]:1}")
  ((${#args[@]} == 1)) || usage

  if [[ ${args[0]} == status ]]; then
    status
    return
  fi

  load_config
  [[ -x $WS_LIB/host/install-site-units ]] ||
    ws_die "$WS_LIB is not installed; run ops/host/bootstrap.sh"

  exec 9>>"$SITE_ROOT/.deploy.lock"
  flock -n 9 || ws_die "another deploy of $SITE is running"

  # Keep going if the SSH connection drops mid-deploy, and keep a copy of
  # everything in the journal (journalctl -t site-<name>-deploy).
  trap '' HUP
  exec > >(tee --output-error=warn-nopipe >(systemd-cat --identifier="site-$SITE-deploy")) 2>&1
  trap on_exit EXIT

  case ${args[0]} in
    rollback) rollback ;;
    *) deploy "${args[0]}" ;;
  esac
}

main "$@"
