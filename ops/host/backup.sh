#!/bin/bash
# backup.sh: dump every site database (pg_dump -Fc) plus the cluster's roles,
# keep BACKUP_KEEP_DAYS days locally and copy the dumps to BACKUP_REMOTE with
# rclone. Runs as postgres from wagtail-sites-backup.service, which loads
# /etc/wagtail-sites/backup.env and holds the nightly lock. Restoring is
# described in ops/README.md.
set -Eeuo pipefail
umask 077

here=$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")
# shellcheck source=SCRIPTDIR/../lib/common.sh
source "$here/../lib/common.sh"

readonly BACKUP_DIR=/var/backups/wagtail-sites

main() {
  [[ $(id -un) == postgres ]] ||
    ws_die "run as postgres: systemctl start wagtail-sites-backup.service"
  local keep=${BACKUP_KEEP_DAYS:-7} stamp host dbs db failed=0
  [[ $keep =~ ^[0-9]+$ ]] || ws_die "BACKUP_KEEP_DAYS must be a number"
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  host=$(hostname -s)

  pg_dumpall --globals-only --no-role-passwords >"$BACKUP_DIR/globals-$stamp.sql.partial"
  mv -f -- "$BACKUP_DIR/globals-$stamp.sql.partial" "$BACKUP_DIR/globals-$stamp.sql"

  dbs=$(psql --no-psqlrc -XAtq -c \
    "SELECT datname FROM pg_database WHERE NOT datistemplate AND datname <> 'postgres' ORDER BY 1")
  while IFS= read -r db; do
    [[ -n $db ]] || continue
    if ! ws_valid_site "$db"; then
      ws_warn "skipping database $db (not a site name)"
      continue
    fi
    mkdir -p -- "$BACKUP_DIR/$db"
    if pg_dump --format=custom --file="$BACKUP_DIR/$db/$db-$stamp.dump.partial" "$db"; then
      mv -f -- "$BACKUP_DIR/$db/$db-$stamp.dump.partial" "$BACKUP_DIR/$db/$db-$stamp.dump"
    else
      ws_warn "pg_dump failed for $db"
      rm -f -- "$BACKUP_DIR/$db/$db-$stamp.dump.partial"
      failed=1
    fi
  done <<<"$dbs"

  find "$BACKUP_DIR" -type f \( -name '*.dump' -o -name '*.sql' \) -mtime +"$keep" -delete

  if [[ -z ${BACKUP_REMOTE-} ]]; then
    ws_die "BACKUP_REMOTE is not set in $WS_ETC/backup.env; dumps are local only"
  fi
  # copy, not sync: the backup never deletes off-site objects (an R2
  # lifecycle rule expires them), and --immutable refuses to overwrite one.
  rclone copy --immutable --exclude '*.partial' "$BACKUP_DIR" "$BACKUP_REMOTE/$host"

  ((failed == 0)) || ws_die "some databases were not backed up"
  ws_log "backup $stamp complete"
}

main "$@"
