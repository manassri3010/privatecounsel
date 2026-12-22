#!/usr/bin/env bash
# Restores a backup made by scripts/backup.sh (#94) into this stack. It REPLACES the database and the
# uploaded files with the backup's.
#
#   scripts/restore.sh backups/privatecounsel-20261222T020000Z.tar      asks before replacing anything
#   scripts/restore.sh --yes backups/privatecounsel-...tar.gpg          doesn't ask (for scripts)
#
# An encrypted archive (.gpg) needs BACKUP_PASSPHRASE_FILE, the same as when it was made.
# On a new server: install, set up .env, start the stack once (docker compose --profile gpu up -d), then
# run this. The API is stopped while the restore runs, and started again afterwards. If the backup is
# older than the code, the API applies the newer migrations when it starts (decision 015).
set -euo pipefail

COMPOSE=${COMPOSE:-docker compose}
yes=no
if [ "${1:-}" = "--yes" ]; then yes=yes; shift; fi
if [ $# -ne 1 ] || [ ! -f "$1" ]; then
  echo "Usage: scripts/restore.sh [--yes] BACKUP_ARCHIVE" >&2
  exit 2
fi
# Paths given relative to where you ran the script, made absolute before moving to the repo.
absolute() { (cd "$(dirname "$1")" && echo "$PWD/$(basename "$1")"); }
archive=$(absolute "$1")
[ -n "${BACKUP_PASSPHRASE_FILE:-}" ] && BACKUP_PASSPHRASE_FILE=$(absolute "$BACKUP_PASSPHRASE_FILE")
cd "$(dirname "$0")/.."

umask 077
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

case "$archive" in
  *.gpg)
    if [ -z "${BACKUP_PASSPHRASE_FILE:-}" ]; then
      echo "$archive is encrypted: set BACKUP_PASSPHRASE_FILE to the file holding its passphrase." >&2
      exit 1
    fi
    gpg --batch --quiet --pinentry-mode loopback --passphrase-file "$BACKUP_PASSPHRASE_FILE" \
        -o "$work/backup.tar" -d "$archive"
    tar -C "$work" -xf "$work/backup.tar" ;;
  *) tar -C "$work" -xf "$archive" ;;
esac

for f in manifest.txt db.dump uploads.tar.gz; do
  [ -f "$work/$f" ] || { echo "Not a PrivateCounsel backup: $f is missing from $archive." >&2; exit 1; }
done
# The checksums catch a truncated or corrupted copy before anything is replaced.
if command -v sha256sum >/dev/null; then sha="sha256sum"; else sha="shasum -a 256"; fi
if ! (cd "$work" && grep -E '^[0-9a-f]{64}  ' manifest.txt | $sha -c --quiet - >/dev/null 2>&1); then
  echo "The backup's checksums don't match: the archive is damaged. Nothing was changed." >&2
  exit 1
fi

echo "Backup:"
sed 's/^/  /' "$work/manifest.txt" | grep -vE '^  [0-9a-f]{64}'
if [ "$yes" != yes ]; then
  read -r -p "This replaces the database and the uploaded files in this stack. Type 'restore' to go on: " answer
  [ "$answer" = restore ] || { echo "Nothing was changed."; exit 1; }
fi

api_was_running=$($COMPOSE ps --status running --services 2>/dev/null | grep -qx api && echo yes || echo no)
if [ "$api_was_running" = yes ]; then echo "Stopping the API..."; $COMPOSE stop api; fi
$COMPOSE up -d --wait db

echo "Restoring the database..."
# --clean --if-exists drops each object before recreating it, so this works on a database the API has
# already migrated. --single-transaction: if anything fails, the database is left as it was.
$COMPOSE exec -T db sh -c \
  'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --single-transaction' \
  < "$work/db.dump"

echo "Restoring the uploaded files..."
$COMPOSE run --rm --no-deps -T files sh -c 'find /uploads -mindepth 1 -delete && tar -C /uploads -xzf -' \
  < "$work/uploads.tar.gz"

if [ "$api_was_running" = yes ]; then echo "Starting the API..."; $COMPOSE up -d api; fi
echo "Restored from $archive."
