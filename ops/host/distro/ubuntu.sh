# shellcheck shell=bash disable=SC2034  # settings are used by bootstrap.sh
# Ubuntu specifics for bootstrap.sh: packages, the PostgreSQL apt repository,
# automatic security updates and the Debian file layout. Porting the kit to
# another distribution means providing these same functions and settings.

readonly DISTRO_SUPPORTED="Ubuntu 26.04 LTS"
readonly PG_CONF_DIR=/etc/postgresql/$PG_MAJOR/main
readonly PG_CREATECLUSTER_DIR=/etc/postgresql-common/createcluster.d
readonly NGINX_SITES_AVAILABLE=/etc/nginx/sites-available
readonly NGINX_SITES_ENABLED=/etc/nginx/sites-enabled

distro_check() {
  local id="" version=""
  # shellcheck source=/dev/null
  id=$(. /etc/os-release && printf '%s' "$ID")
  # shellcheck source=/dev/null
  version=$(. /etc/os-release && printf '%s' "$VERSION_ID")
  [[ $id == ubuntu && $version == 26.04 ]] ||
    ws_die "this host runs $id $version; bootstrap.sh supports $DISTRO_SUPPORTED"
}

distro_install() {
  local attempt
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends "$@"
  # Upgrading libc6 re-executes systemd; wait until it answers again before
  # the next systemctl call.
  for attempt in {1..30}; do
    systemctl show --property=Version >/dev/null 2>&1 && return 0
    sleep 1
  done
  ws_die "systemd is not answering after package installation"
}

distro_install_base() {
  apt-get update -q
  distro_install ca-certificates curl git jq nftables nginx openssl rclone \
    unattended-upgrades postgresql-common
}

# PostgreSQL from the PGDG repository (the project's own packages), set up by
# the helper script that ships with postgresql-common.
distro_install_postgres() {
  if [[ ! -f /etc/apt/sources.list.d/pgdg.sources ]]; then
    /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
  fi
  distro_install "postgresql-$PG_MAJOR"
}

# Security updates install themselves daily. PostgreSQL (PGDG) updates are
# left to the operator because they restart the server for every site.
distro_enable_auto_updates() {
  cat >/etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
}
