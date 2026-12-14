#!/bin/bash
# provision.sh: create or update one site on the host. Run as root from a
# checkout of the starter (or of any site built from it). Safe to re-run;
# options given again overwrite the stored values.
#
#   provision.sh <site> --domain cms.example.com \
#       --repo git@github.com:example/site.git \
#       [--deploy-key 'ssh-ed25519 AAAA... github-actions' | --deploy-key FILE] \
#       [--tls-cert FILE --tls-key FILE]
#
# Sets up the Linux user (and its Postgres role and database, peer auth),
# /srv/sites/<site>/releases, /etc/wagtail-sites/env/<site>.env from
# backend/.env.example, /etc/wagtail-sites/sites/<site>.conf, a read-only key
# for fetching the repository, the GitHub Actions deploy key (forced to
# deploy.sh only) and the Nginx server block. The first deploy installs the
# systemd units.
set -Eeuo pipefail
umask 022

here=$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")
# shellcheck source=SCRIPTDIR/../lib/common.sh
source "$here/../lib/common.sh"

readonly REPO_ROOT=${here%/ops/site}
readonly DOMAIN_RE='^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$'
readonly KEY_RE='^(ssh-ed25519|sk-ssh-ed25519@openssh\.com|ecdsa-sha2-nistp(256|384|521)|ssh-rsa) [A-Za-z0-9+/=]+( .*)?$'
# GitHub's published SSH host key (also in `GET https://api.github.com/meta`).
readonly GITHUB_HOST_KEY='github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl'

site="" site_root="" conf_file=""
opt_domain="" opt_repo="" opt_key="" opt_cert="" opt_tls_key=""
declare -A conf=()
todo=()

usage() {
  cat >&2 <<'EOF'
usage: provision.sh <site> --domain HOST --repo URL
           [--deploy-key 'PUBLIC KEY' | --deploy-key FILE]
           [--tls-cert FILE --tls-key FILE]
EOF
  exit 2
}

parse_args() {
  (($# >= 1)) || usage
  site=$1
  shift
  while (($#)); do
    (($# >= 2)) || usage
    case $1 in
      --domain) opt_domain=$2 ;;
      --repo) opt_repo=$2 ;;
      --deploy-key) opt_key=$2 ;;
      --tls-cert) opt_cert=$2 ;;
      --tls-key) opt_tls_key=$2 ;;
      *) usage ;;
    esac
    shift 2
  done
  ws_valid_site "$site" || ws_die "site names match $WS_SITE_RE (no hyphens)"
  site_root=$WS_SITES_ROOT/$site
  conf_file=$WS_ETC/sites/$site.conf
}

# Replace KEY=... in FILE (or append it), keeping the file's owner and mode.
set_kv() {
  local file=$1 key=$2 value=$3 line found=0 tmp
  tmp=$(mktemp)
  while IFS= read -r line || [[ -n $line ]]; do
    if [[ $line =~ ^[[:space:]]*${key}[[:space:]]*= ]]; then
      line="$key=$value"
      found=1
    fi
    printf '%s\n' "$line"
  done <"$file" >"$tmp"
  ((found)) || printf '%s=%s\n' "$key" "$value" >>"$tmp"
  cat -- "$tmp" >"$file"
  rm -f -- "$tmp"
}

random_secret() {
  openssl rand -hex 32
}

# Everything inside the site's home belongs to the site, which may have
# swapped any entry for a symlink, so root never reads or changes anything
# there in place: it acts as the site, or renames a new directory in.
as_site() {
  runuser -u "$site" -- "$@"
}

# Create a directory in the site's home with an owner, group and mode the
# site could not set itself (www-data). It is made in root-owned
# WS_SITES_ROOT and renamed into place: a rename replaces a planted symlink
# instead of following it. An existing entry is left alone.
make_site_dir() {
  local path=$1 owner=$2 mode=$3 tmp
  [[ ! -e $path && ! -L $path ]] || return 0
  tmp=$(mktemp -d "$WS_SITES_ROOT/.provision.XXXXXX")
  chown -- "$owner" "$tmp"
  chmod -- "$mode" "$tmp"
  mv -T -- "$tmp" "$path"
}

# --- steps ----------------------------------------------------------------

write_config() {
  install -d -m 0755 "$WS_ETC/sites"
  if [[ ! -f $conf_file ]]; then
    [[ -n $opt_domain && -n $opt_repo ]] || ws_die "a new site needs --domain and --repo"
    cat >"$conf_file" <<EOF
# Settings for site $site, read by deploy.sh, install-site-units and
# provision.sh. Edit as root: memory/idle values apply on the next deploy,
# DOMAIN/TLS_* when provision.sh runs again. Plain KEY=VALUE lines.
REPO_URL=
DOMAIN=
TLS_CERT=/etc/ssl/wagtail-sites/$site.pem
TLS_KEY=/etc/ssl/wagtail-sites/$site.key
KEEP_RELEASES=5
IDLE_TIMEOUT=15min
WEB_MEMORY_HIGH=300M
WEB_MEMORY_MAX=400M
TASK_MEMORY_HIGH=250M
TASK_MEMORY_MAX=350M
SITE_MEMORY_MAX=1500M
EOF
    chmod 0644 "$conf_file"
  fi
  [[ -z $opt_domain ]] || set_kv "$conf_file" DOMAIN "$opt_domain"
  [[ -z $opt_repo ]] || set_kv "$conf_file" REPO_URL "$opt_repo"
  [[ -z $opt_cert ]] || set_kv "$conf_file" TLS_CERT "$(readlink -f -- "$opt_cert")"
  [[ -z $opt_tls_key ]] || set_kv "$conf_file" TLS_KEY "$(readlink -f -- "$opt_tls_key")"

  ws_load_kv "$conf_file" conf
  [[ ${conf[DOMAIN]-} =~ $DOMAIN_RE ]] || ws_die "invalid DOMAIN in $conf_file"
  [[ ${conf[REPO_URL]-} =~ ^[A-Za-z0-9@:/._~+-]+$ ]] || ws_die "invalid REPO_URL in $conf_file"
}

create_user() {
  if getent passwd "$site" >/dev/null; then
    local home
    home=$(getent passwd "$site" | cut -d: -f6)
    [[ $home == "$site_root" ]] || ws_die "user $site exists and is not a site (home $home)"
    usermod --append --groups "$WS_GROUP" "$site"
  else
    ws_log "creating user $site"
    useradd --system --user-group --groups "$WS_GROUP" --home-dir "$site_root" \
      --no-create-home --shell /bin/bash "$site"
    # No password, but not "locked" either: sshd refuses locked accounts even
    # for key logins on some configurations.
    usermod --password '*' "$site"
  fi
}

create_dirs() {
  # Nginx (www-data) reads static files from the releases; nobody else may
  # read anything. New release files inherit the group through setgid.
  install -d -o "$site" -g "$WS_WEB_GROUP" -m 0750 "$site_root"
  make_site_dir "$site_root/releases" "$site:$WS_WEB_GROUP" 2750
  make_site_dir "$site_root/.ssh" "$site:$site" 0700
  if ! as_site test -d "$site_root/repo.git"; then
    as_site git init --quiet --bare "$site_root/repo.git"
  fi
}

# The site reads its environment (deploy.sh does) but cannot change it, and
# systemd reads it as root from a path the site cannot redirect.
write_env() {
  local env_file=$WS_ENV_DIR/$site.env example=$REPO_ROOT/backend/.env.example key
  install -d -m 0755 "$WS_ENV_DIR"
  if [[ -f $env_file ]]; then
    chown "root:$site" "$env_file"
    chmod 0640 "$env_file"
    return
  fi
  [[ -f $example ]] || ws_die "$example not found; run provision.sh from a site checkout"
  ws_log "creating $env_file from backend/.env.example"
  install -m 0640 -o root -g "$site" /dev/null "$env_file"
  {
    printf '# Production environment for %s, generated by provision.sh on %s.\n' \
      "$site" "$(date -u +%F)"
    printf '# Plain KEY=VALUE lines (read by systemd and deploy.sh; no shell syntax).\n\n'
    cat -- "$example"
  } >"$env_file"

  local -A values=(
    [WORK_ENV]=production
    [ALLOWED_HOSTS]=${conf[DOMAIN]}
    [CSRF_TRUSTED_ORIGINS]=https://${conf[DOMAIN]}
    [WAGTAILADMIN_BASE_URL]=https://${conf[DOMAIN]}
    [DATABASE_NAME]=$site
    [DATABASE_USER]=$site
    [DATABASE_HOST]=""
    [DATABASE_PORT]=""
    [DATABASE_PASSWORD]=""
    [SECRET_KEY]=$(random_secret)
    [HEADLESS_BUILD_TOKEN]=$(random_secret)
    [HEADLESS_PREVIEW_TOKEN]=$(random_secret)
    [FORMS_SIGNING_SECRET]=$(random_secret)
  )
  for key in "${!values[@]}"; do
    set_kv "$env_file" "$key" "${values[$key]}"
  done

  # Placeholders would satisfy the backend's required-variable check, so
  # blank them: production then refuses to start until they are filled in.
  local -A env=()
  local -a review=()
  ws_load_kv "$env_file" env
  for key in "${!env[@]}"; do
    [[ ${env[$key]} == replace-me ]] && set_kv "$env_file" "$key" ""
    [[ -v values[$key] ]] || review+=("$key")
  done
  if ((${#review[@]})); then
    todo+=("fill in or review with \`sudoedit $env_file\`: $(printf '%s\n' "${review[@]}" | sort | paste -sd ' ' -)")
  fi
  todo+=("copy from $env_file to the frontend's Cloudflare settings: HEADLESS_BUILD_TOKEN (as CMS_BUILD_TOKEN), HEADLESS_PREVIEW_TOKEN (as CMS_PREVIEW_TOKEN) and FORMS_SIGNING_SECRET")
}

create_database() {
  local owner
  ws_log "ensuring Postgres role and database $site"
  runuser -u postgres -- psql --no-psqlrc --quiet -v ON_ERROR_STOP=1 -v site="$site" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN CONNECTION LIMIT 20', :'site')
  WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'site') \gexec
SELECT format('CREATE DATABASE %I OWNER %I', :'site', :'site')
  WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'site') \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'site') \gexec
SQL
  # psql expands :'site' only in input it reads, not in -c strings.
  owner=$(runuser -u postgres -- psql --no-psqlrc -XAtq -v ON_ERROR_STOP=1 -v site="$site" \
    <<<"SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = :'site'")
  [[ $owner == "$site" ]] || ws_die "database $site is owned by $owner, not $site"
}

# The VPS fetches the repository with its own read-only key.
setup_repo_access() {
  local key=$site_root/.ssh/id_ed25519 known=$site_root/.ssh/known_hosts host
  if ! as_site test -f "$key"; then
    as_site ssh-keygen -q -t ed25519 -N '' -C "$site@$(hostname -s) read-only" -f "$key"
  fi
  host=""
  [[ ${conf[REPO_URL]} =~ ^(ssh://)?[^@/]+@([^:/]+)[:/] ]] && host=${BASH_REMATCH[2]}
  if [[ $host == github.com ]]; then
    as_site touch "$known"
    if ! as_site grep -qxF -- "$GITHUB_HOST_KEY" "$known"; then
      printf '%s\n' "$GITHUB_HOST_KEY" | as_site tee -a -- "$known" >/dev/null
    fi
  elif [[ -n $host ]]; then
    todo+=("add $host's SSH host key to $known")
  fi
  todo+=("add this read-only deploy key to ${conf[REPO_URL]}: $(as_site cat -- "$key.pub")")
}

# GitHub Actions logs in with this key and can only run deploy.sh: sshd's
# Match block for the sites group forces the command too (bootstrap.sh).
install_deploy_key() {
  local file=/etc/ssh/authorized_keys.d/$site line tmp
  if [[ -n $opt_key ]]; then
    [[ ! -f $opt_key ]] || opt_key=$(<"$opt_key")
    [[ $opt_key =~ $KEY_RE ]] || ws_die "--deploy-key must be one public key line"
    tmp=$(mktemp)
    printf '%s\n' "$opt_key" >"$tmp"
    ssh-keygen -l -f "$tmp" >/dev/null || ws_die "--deploy-key is not a valid public key"
    rm -f -- "$tmp"
    line="command=\"$WS_LIB/site/deploy.sh\",restrict $opt_key"
    install -d -m 0755 /etc/ssh/authorized_keys.d
    printf '%s\n' "$line" >"$file.tmp"
    chmod 0644 "$file.tmp"
    mv -f -- "$file.tmp" "$file"
  fi
  if [[ ! -s $file ]]; then
    todo+=("re-run with --deploy-key <public key> for GitHub Actions")
  fi
}

install_nginx_site() {
  local available=/etc/nginx/sites-available/site-$site.conf
  local enabled=/etc/nginx/sites-enabled/site-$site.conf
  local cert=${conf[TLS_CERT]} key=${conf[TLS_KEY]} tmp backup=""

  tmp=$(mktemp)
  ws_render "$here/templates/nginx.conf" "$tmp" \
    SITE="$site" SITE_ROOT="$site_root" DOMAIN="${conf[DOMAIN]}" \
    HTTP_SOCKET="$WS_RUN/$site.sock" TLS_CERT="$cert" TLS_KEY="$key"

  if [[ ! -f $cert || ! -f $key ]]; then
    install -m 0644 "$tmp" "$available"
    rm -f -- "$tmp"
    todo+=("install the Cloudflare Origin CA certificate as $cert and its key as $key (mode 600), then re-run provision.sh to enable Nginx")
    return
  fi
  [[ $(stat -c %a -- "$key") == 600 ]] || ws_warn "$key should be mode 600"

  if [[ -f $available ]]; then
    backup=$(mktemp)
    cp -p -- "$available" "$backup"
  fi
  install -m 0644 "$tmp" "$available"
  rm -f -- "$tmp"
  ln -sfn -- "$available" "$enabled"
  if ! nginx -t -q; then
    if [[ -n $backup ]]; then
      mv -f -- "$backup" "$available"
    else
      rm -f -- "$enabled" "$available"
    fi
    ws_die "nginx rejected the configuration for $site; previous state restored"
  fi
  [[ -z $backup ]] || rm -f -- "$backup"
  systemctl reload nginx
}

report() {
  local host_key item
  host_key=$(cut -d' ' -f1-2 /etc/ssh/ssh_host_ed25519_key.pub)
  ws_log "$site is provisioned"
  cat <<EOF

GitHub repository settings for ${conf[REPO_URL]}:
  variables (repository): DEPLOY_HOST=<this host>  DEPLOY_USER=$site
  secrets (environment "production"):
    DEPLOY_SSH_KEY      the private half of the --deploy-key
    DEPLOY_KNOWN_HOSTS  <DEPLOY_HOST> $host_key
EOF
  if ((${#todo[@]})); then
    printf '\nStill to do:\n'
    for item in "${todo[@]}"; do
      printf '  - %s\n' "$item"
    done
  fi
}

main() {
  ws_require_root
  parse_args "$@"
  getent group "$WS_GROUP" >/dev/null || ws_die "group $WS_GROUP is missing; run ops/host/bootstrap.sh first"

  write_config
  create_user
  create_dirs
  write_env
  create_database
  setup_repo_access
  install_deploy_key
  install_nginx_site
  report
}

main "$@"
