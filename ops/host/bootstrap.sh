#!/bin/bash
# bootstrap.sh: prepare a VPS to host many Wagtail site backends. Run as root
# from a checkout of the starter. Safe to re-run; re-running is also how the
# host kit, uv and the shared Python are upgraded.
#
# Sets up PostgreSQL (PGDG) for many small databases with peer auth, Nginx
# (Cloudflare-only, real client IPs), uv and the shared uv-managed Python, the
# nftables firewall, automatic security updates, the `sites` group with its
# sudo and sshd rules, /srv/sites, the host kit in /usr/local/lib/wagtail-sites,
# /etc/ssl/wagtail-sites for the sites' certificates, and the timers that
# refresh Cloudflare's IP ranges and back up databases.
set -Eeuo pipefail
umask 022

here=$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")
# shellcheck source=SCRIPTDIR/../lib/common.sh
source "$here/../lib/common.sh"

readonly PG_MAJOR=18
# Python minor versions the sites may pin in .python-version (space-separated).
readonly PYTHON_VERSIONS=${PYTHON_VERSIONS:-3.14}
# uv is pinned and checksummed; bump all three together.
readonly UV_VERSION=0.13.15
declare -rA UV_SHA256=(
  [x86_64]=0bfe1e1319fcf977189b2cae1e39de6525f9412714a580b5c6d209d03e7dceab
  [aarch64]=9c7ffc5ef480251577f6388ef1c09b5d717a61df5b23bdbd03ebf63ee9102767
)
readonly FILES=$here/files

# shellcheck source=SCRIPTDIR/distro/ubuntu.sh
source "$here/distro/ubuntu.sh"

SSH_PORTS=22

# Render a file from files/ (host placeholders) and install it if it changed.
install_file() {
  local name=$1 dest=$2 mode=$3 owner=${4:-root:root} tmp rc=1
  tmp=$(mktemp)
  ws_render "$FILES/$name" "$tmp" \
    WS_LIB="$WS_LIB" WS_ETC="$WS_ETC" WS_GROUP="$WS_GROUP" WS_RUN="$WS_RUN" \
    WS_LOCK_DIR="$WS_LOCK_DIR" SSH_PORTS="$SSH_PORTS"
  if ws_install_if_changed "$tmp" "$dest" "$mode" "$owner"; then
    ws_log "updated $dest"
    rc=0
  fi
  rm -f -- "$tmp"
  return "$rc"
}

setup_postgres() {
  local restart=0 conf_dir=$PG_CONF_DIR
  install_file createcluster.conf "$PG_CREATECLUSTER_DIR/50-wagtail-sites.conf" 0644 || true
  distro_install_postgres
  if install_file postgresql.conf "$conf_dir/conf.d/50-wagtail-sites.conf" 0644; then
    restart=1
  fi
  if install_file pg_hba.conf "$conf_dir/pg_hba.conf" 0640 postgres:postgres; then
    restart=1
  fi
  systemctl enable --quiet postgresql
  if ((restart)); then
    systemctl restart postgresql
  else
    systemctl start postgresql
  fi
}

setup_uv() {
  local arch tmp version
  arch=$(uname -m)
  [[ -n ${UV_SHA256[$arch]-} ]] || ws_die "no pinned uv build for $arch"
  version=$(/usr/local/bin/uv --version 2>/dev/null || true)
  if [[ $version != "uv $UV_VERSION "* ]]; then
    ws_log "installing uv $UV_VERSION"
    tmp=$(mktemp -d)
    curl --silent --show-error --fail --location --output "$tmp/uv.tar.gz" \
      "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$arch-unknown-linux-gnu.tar.gz"
    printf '%s  %s\n' "${UV_SHA256[$arch]}" "$tmp/uv.tar.gz" | sha256sum --check --quiet -
    tar -xzf "$tmp/uv.tar.gz" -C "$tmp"
    install -m 0755 "$tmp/uv-$arch-unknown-linux-gnu/uv" "$tmp/uv-$arch-unknown-linux-gnu/uvx" /usr/local/bin/
    rm -rf -- "$tmp"
  fi

  # One read-only interpreter per minor version for every site. Venvs link to
  # the minor-version directory, so patch upgrades apply on the next start.
  install -d -m 0755 "$WS_PYTHON_DIR"
  local python
  for python in $PYTHON_VERSIONS; do
    UV_PYTHON_INSTALL_DIR=$WS_PYTHON_DIR uv python install --no-bin --upgrade "$python"
  done
}

install_kit() {
  local file
  ws_install_if_changed "$here/../lib/common.sh" "$WS_LIB/lib/common.sh" 0644 || true
  for file in host/install-site-units host/cloudflare-ips.sh host/backup.sh site/deploy.sh; do
    ws_install_if_changed "$here/../$file" "$WS_LIB/$file" 0755 || true
  done
  ws_log "host kit installed in $WS_LIB"
}

setup_accounts() {
  local tmp
  getent group "$WS_GROUP" >/dev/null || groupadd --system "$WS_GROUP"
  install -d -m 0755 "$WS_SITES_ROOT" "$WS_ETC" "$WS_ETC/sites" "$WS_ENV_DIR" \
    /etc/ssh/authorized_keys.d

  tmp=$(mktemp)
  ws_render "$FILES/sudoers" "$tmp" WS_GROUP="$WS_GROUP" WS_LIB="$WS_LIB"
  visudo -c -q -f "$tmp" || ws_die "sudoers file failed validation"
  ws_install_if_changed "$tmp" /etc/sudoers.d/wagtail-sites 0440 || true
  rm -f -- "$tmp"

  if install_file sshd.conf /etc/ssh/sshd_config.d/50-wagtail-sites.conf 0644; then
    if ! sshd -t; then
      rm -f /etc/ssh/sshd_config.d/50-wagtail-sites.conf
      ws_die "sshd rejected the configuration; it was removed again"
    fi
    systemctl try-reload-or-restart ssh.service
  fi
}

setup_systemd() {
  install_file site.slice /etc/systemd/system/site.slice 0644 || true
  install_file tmpfiles.conf /etc/tmpfiles.d/wagtail-sites.conf 0644 || true
  systemd-tmpfiles --create /etc/tmpfiles.d/wagtail-sites.conf

  local unit
  for unit in wagtail-sites-backup.service wagtail-sites-backup.timer \
    wagtail-sites-cloudflare-ips.service wagtail-sites-cloudflare-ips.timer; do
    install_file "$unit" "/etc/systemd/system/$unit" 0644 || true
  done
  systemctl daemon-reload

  install -d -o postgres -g postgres -m 0700 /var/backups/wagtail-sites
  if [[ ! -f $WS_ETC/backup.env ]]; then
    install -m 0600 "$here/backup.env.example" "$WS_ETC/backup.env"
  fi
  systemctl enable --quiet --now wagtail-sites-cloudflare-ips.timer wagtail-sites-backup.timer
}

setup_nginx() {
  # Only root reads the certificates and keys: Nginx loads them before it
  # drops its privileges.
  install -d -o root -g root -m 0700 "$WS_TLS_DIR"
  install_file nginx-http.conf /etc/nginx/conf.d/wagtail-sites.conf 0644 || true
  install_file nginx-default.conf "$NGINX_SITES_AVAILABLE/000-default.conf" 0644 || true
  ln -sfn -- "$NGINX_SITES_AVAILABLE/000-default.conf" "$NGINX_SITES_ENABLED/000-default.conf"
  rm -f -- "$NGINX_SITES_ENABLED/default"
  nginx -t -q
  systemctl enable --quiet nginx
  systemctl reload-or-restart nginx
}

# HTTP(S) only from Cloudflare, SSH from anywhere (keys only). The existing
# SSH session survives because established connections stay accepted.
setup_firewall() {
  local ports
  ports=$(sshd -T 2>/dev/null | awk '$1 == "port" { print $2 }' | sort -un | paste -sd, -)
  [[ $ports =~ ^[0-9]+(,[0-9]+)*$ ]] && SSH_PORTS=$ports
  install_file wagtail-sites.nft /etc/nftables.d/wagtail-sites.nft 0644 || true
  install_file nftables.conf /etc/nftables.conf 0755 || true

  "$WS_LIB/host/cloudflare-ips.sh"
  nft -c -f /etc/nftables.conf
  # Loads /etc/nftables.conf (a reload when already active). Our file only
  # replaces its own table, so other tables (ufw, a container runtime) stay.
  systemctl enable --quiet nftables
  systemctl reload-or-restart nftables

  if command -v ufw >/dev/null && [[ $(ufw status) == 'Status: active'* ]]; then
    ws_log "disabling ufw (nftables now manages the firewall)"
    ufw disable
  fi
  ws_log "firewall active: SSH on $SSH_PORTS, 80/443 from Cloudflare only"
}

main() {
  ws_require_root
  distro_check
  distro_install_base
  setup_postgres
  setup_uv
  install_kit
  setup_accounts
  setup_systemd
  setup_nginx
  setup_firewall
  distro_enable_auto_updates

  ws_log "host ready"
  cat <<EOF

Next:
  - fill in $WS_ETC/backup.env (R2 credentials), then test it with
    systemctl start wagtail-sites-backup.service
  - add sites with ops/site/provision.sh
EOF
}

main "$@"
