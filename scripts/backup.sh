#!/usr/bin/env bash
# Backs up PrivateCounsel (#94): the database and the uploaded files, in one dated archive.
#
#   scripts/backup.sh            writes backups/privatecounsel-YYYYMMDDTHHMMSSZ.tar
#
# Run it from anywhere, while the stack is up: pg_dump takes a consistent snapshot without stopping the
# database. Settings, all optional, from the environment or .env:
#   BACKUP_DIR              where archives go (default: backups/ in the repo, which git ignores).
#                           Set in .env, a relative path is relative to the repo.
#   BACKUP_KEEP             how many archives to keep; older ones are deleted (default 14, 0 keeps all)
#   BACKUP_PASSPHRASE_FILE  a file holding a passphrase: the archive is encrypted with it (gpg, AES-256)
#                           and gets a .gpg suffix. Keep the passphrase somewhere other than the backups.
#
# The archive holds client documents and every user's password hash, so it is as sensitive as the server.
# It does not hold .env: back that up separately (see docs/install.md).
set -euo pipefail

# Paths given relative to where you ran the script, made absolute before moving to the repo.
absolute() { (cd "$(dirname "$1")" && echo "$PWD/$(basename "$1")"); }
[ -n "${BACKUP_DIR:-}" ] && mkdir -p "$BACKUP_DIR" && BACKUP_DIR=$(absolute "$BACKUP_DIR")
[ -n "${BACKUP_PASSPHRASE_FILE:-}" ] && BACKUP_PASSPHRASE_FILE=$(absolute "$BACKUP_PASSPHRASE_FILE")
cd "$(dirname "$0")/.."
COMPOSE=${COMPOSE:-docker compose}   # the backup test points this at a separate compose project
if [ -f .env ]; then
  # Only the BACKUP_ settings are read from .env, and only if they aren't set already.
  while IFS='=' read -r key value; do
    case "$key" in BACKUP_DIR|BACKUP_KEEP|BACKUP_PASSPHRASE_FILE) [ -z "${!key:-}" ] && export "$key=$value" ;; esac
  done < <(grep -E '^BACKUP_[A-Z_]+=' .env || true)
fi
BACKUP_DIR=${BACKUP_DIR:-backups}
BACKUP_KEEP=${BACKUP_KEEP:-14}

umask 077   # the archive, and everything on the way to it, readable by this user only
mkdir -p "$BACKUP_DIR"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
stamp=$(date -u +%Y%m%dT%H%M%SZ)
name="privatecounsel-$stamp"

echo "Dumping the database..."
# Custom format (-Fc): compressed, and pg_restore can restore it into a database that already has tables.
$COMPOSE exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$work/db.dump"

echo "Copying the uploaded files..."
$COMPOSE run --rm --no-deps -T files tar -C /uploads -czf - . > "$work/uploads.tar.gz"

migrations=$($COMPOSE exec -T db sh -c \
  'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tA -c "SELECT name FROM schema_migrations ORDER BY name"' \
  2>/dev/null | tr '\n' ' ' || true)
{
  echo "created: $stamp"
  echo "commit: $(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
  echo "migrations: ${migrations:-unknown}"
  if command -v sha256sum >/dev/null; then sha="sha256sum"; else sha="shasum -a 256"; fi
  (cd "$work" && $sha db.dump uploads.tar.gz)
} > "$work/manifest.txt"

archive="$BACKUP_DIR/$name.tar"
tar -C "$work" -cf "$work/$name.tar" manifest.txt db.dump uploads.tar.gz
if [ -n "${BACKUP_PASSPHRASE_FILE:-}" ]; then
  gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-file "$BACKUP_PASSPHRASE_FILE" \
      --symmetric --cipher-algo AES256 -o "$archive.gpg" "$work/$name.tar"
  archive="$archive.gpg"
else
  mv "$work/$name.tar" "$archive"
fi
echo "Backup written: $archive ($(du -h "$archive" | cut -f1))"

if [ "$BACKUP_KEEP" -gt 0 ]; then
  # Names sort by date (the glob expands sorted), so all but the last BACKUP_KEEP are the oldest.
  shopt -s nullglob
  all=("$BACKUP_DIR"/privatecounsel-*.tar "$BACKUP_DIR"/privatecounsel-*.tar.gpg)
  IFS=$'\n' all=($(printf '%s\n' "${all[@]}" | sort)); unset IFS
  for ((i = 0; i < ${#all[@]} - BACKUP_KEEP; i++)); do
    rm -f -- "${all[$i]}" && echo "Deleted old backup: ${all[$i]}"
  done
fi
