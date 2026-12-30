# shellcheck shell=bash disable=SC2034  # constants are used by the scripts sourcing this
# Shared constants and helpers for the ops scripts. Sourced, never executed.

# The per-site tree, the host config and the host kit (where bootstrap.sh
# installs these scripts). Unprivileged runs (the ops tests) may relocate
# them; root always uses the real paths so nothing can redirect it.
if ((EUID == 0)); then
  WS_SITES_ROOT=/srv/sites
  WS_ETC=/etc/wagtail-sites
  WS_LIB=/usr/local/lib/wagtail-sites
else
  WS_SITES_ROOT=${WS_SITES_ROOT:-/srv/sites}
  WS_ETC=${WS_ETC:-/etc/wagtail-sites}
  WS_LIB=${WS_LIB:-/usr/local/lib/wagtail-sites}
fi
readonly WS_SITES_ROOT WS_ETC WS_LIB

# Each site's production environment, <site>.env, root:<site> mode 640.
# systemd reads EnvironmentFile= as root and follows symlinks, so the file
# must sit where only root can create or replace anything along its path:
# never in the site's own tree.
readonly WS_ENV_DIR=$WS_ETC/env

# uv-managed Python interpreters shared by every site.
readonly WS_PYTHON_DIR=/opt/wagtail-sites/python

# Activation sockets (Nginx connects here) and the host-wide nightly lock.
readonly WS_RUN=/run/wagtail-sites
readonly WS_LOCK_DIR=/run/lock/wagtail-sites

# Where provision.sh expects each site's Cloudflare Origin CA certificate and key.
readonly WS_TLS_DIR=/etc/ssl/wagtail-sites

# Every site user is a member of WS_GROUP (sudoers and sshd match on it);
# Nginx runs as WS_WEB_GROUP and reads static files through it.
readonly WS_GROUP=sites
readonly WS_WEB_GROUP=www-data

# A site name is its Linux user, Postgres role and database, and the infix of
# its unit names (site-<name>-<role>). No hyphens: they would make unit names
# ambiguous between sites and need quoting in SQL.
readonly WS_SITE_RE='^[a-z][a-z0-9_]{0,30}$'

# Memory limits in a site's config, in a form systemd's MemoryMax= takes.
readonly WS_MEMORY_RE='^([0-9]+[KMG]?|infinity)$'

ws_log() {
  printf '==> %s\n' "$*" >&2
}

ws_warn() {
  printf 'warning: %s\n' "$*" >&2
}

ws_die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

ws_require_root() {
  ((EUID == 0)) || ws_die "run this as root"
}

ws_valid_site() {
  [[ $1 =~ $WS_SITE_RE ]]
}

# ws_load_kv FILE ARRAY: read KEY=VALUE lines into the associative ARRAY
# without evaluating anything. Supports the subset of systemd's
# EnvironmentFile syntax we write: comments, blank lines, and values that are
# bare or wrapped in matching single or double quotes (no escapes).
ws_load_kv() {
  local file=$1 line key value n=0
  local -n _ws_kv=$2
  [[ -r $file ]] || ws_die "cannot read $file"
  while IFS= read -r line || [[ -n $line ]]; do
    n=$((n + 1))
    line=${line#"${line%%[![:space:]]*}"}
    line=${line%"${line##*[![:space:]]}"}
    [[ -z $line || $line == '#'* || $line == ';'* ]] && continue
    [[ $line =~ ^([A-Za-z_][A-Za-z0-9_]*)[[:space:]]*=[[:space:]]*(.*)$ ]] ||
      ws_die "$file:$n: expected KEY=VALUE"
    key=${BASH_REMATCH[1]}
    value=${BASH_REMATCH[2]}
    if [[ $value =~ ^\"(.*)\"$ || $value =~ ^\'(.*)\'$ ]]; then
      value=${BASH_REMATCH[1]}
    fi
    _ws_kv["$key"]=$value
  done <"$file"
}

# ws_render TEMPLATE OUTPUT KEY=VALUE...: replace @KEY@ placeholders. Fails on
# any placeholder left over so a template and its caller cannot drift apart.
ws_render() {
  local template=$1 output=$2 pair key value content
  shift 2
  content=$(<"$template")
  for pair in "$@"; do
    key=${pair%%=*}
    value=${pair#*=}
    [[ $value != *$'\n'* ]] || ws_die "render: $key contains a newline"
    content=${content//"@${key}@"/"$value"}
  done
  if [[ $content =~ @[A-Z][A-Z0-9_]*@ ]]; then
    ws_die "$template: no value for ${BASH_REMATCH[0]}"
  fi
  printf '%s\n' "$content" >"$output"
}

# ws_install_if_changed SOURCE DEST MODE [OWNER:GROUP]: install SOURCE as DEST
# (root-owned unless told otherwise). Returns 0 if DEST changed, 1 if it was
# already identical.
ws_install_if_changed() {
  local source=$1 dest=$2 mode=$3 owner=${4:-root:root}
  if [[ -f $dest ]] && cmp -s -- "$source" "$dest"; then
    return 1
  fi
  install -D -m "$mode" -o "${owner%%:*}" -g "${owner#*:}" -- "$source" "$dest"
}
