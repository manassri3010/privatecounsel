#!/usr/bin/env bash
# End-to-end test of scripts/backup.sh and scripts/restore.sh (#94), run in CI. It needs Docker, not a GPU.
#
# 1. Starts the database in a separate compose project, migrates it, and adds a user, a matter and a file.
# 2. Backs it up, encrypted, then deletes the project's volumes: the stack is gone.
# 3. Starts a fresh, empty stack, restores the backup into it, and checks that everything came back.
#
# It never touches your own stack: the project has its own name, its own volumes and no published ports.
set -euo pipefail

cd "$(dirname "$0")/.."
project=privatecounsel-backup-test
work=$(mktemp -d)
override="$work/override.yml"
cat > "$override" <<'EOF'
services:
  db:
    ports: !reset []
EOF
# Secrets for the throwaway stack only; .env, if you have one, is left alone.
cat > "$work/test.env" <<EOF
POSTGRES_USER=privatecounsel
POSTGRES_PASSWORD=$(openssl rand -hex 16)
POSTGRES_DB=privatecounsel
EOF
export COMPOSE="docker compose -p $project -f docker-compose.yml -f $override --env-file $work/test.env"
export BACKUP_DIR="$work/backups" BACKUP_KEEP=0
openssl rand -hex 32 > "$work/passphrase"
export BACKUP_PASSPHRASE_FILE="$work/passphrase"
# The api service reads .env; the test never starts it, but compose wants the file to exist.
created_env=no
if [ ! -f .env ]; then cp "$work/test.env" .env; created_env=yes; fi

cleanup() {
  $COMPOSE down -v --remove-orphans >/dev/null 2>&1 || true
  [ "$created_env" = yes ] && rm -f .env
  rm -rf "$work"
}
trap cleanup EXIT

psql() { $COMPOSE exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tA'; }

echo "== 1. A stack with data"
$COMPOSE up -d --wait db
# What ingestion.db.connect does before migrating: pgvector first, then the migrations in order.
{ echo "CREATE EXTENSION IF NOT EXISTS vector;"; cat ingestion/migrations/*.sql; } | psql
psql <<'SQL'
INSERT INTO matters (id, name) VALUES ('sharma-v-gupta', 'Sharma v. Gupta');
INSERT INTO users (email, password_hash, is_admin) VALUES ('admin@firm.example', '$argon2id$test', true);
SQL
$COMPOSE run --rm --no-deps -T files sh -c \
  'mkdir -p /uploads/sharma-v-gupta && printf "%%PDF-1.7 test" > /uploads/sharma-v-gupta/plaint.pdf'

echo "== 2. Back up, then destroy the stack"
scripts/backup.sh
archive=$(ls "$BACKUP_DIR"/privatecounsel-*.tar.gpg)
if tar -tf "$archive" >/dev/null 2>&1; then echo "FAIL: the archive isn't encrypted"; exit 1; fi
$COMPOSE down -v

echo "== 3. Restore into a fresh stack"
$COMPOSE up -d --wait db
[ "$(echo "SELECT to_regclass('users') IS NULL" | psql)" = t ] || { echo "FAIL: the new stack isn't empty"; exit 1; }
scripts/restore.sh --yes "$archive"

fail=0
check() { if [ "$2" = "$3" ]; then echo "ok: $1"; else echo "FAIL: $1: got '$2', expected '$3'"; fail=1; fi; }
check "user restored" "$(echo "SELECT email || ' ' || is_admin FROM users" | psql)" "admin@firm.example true"
check "matter restored" "$(echo "SELECT name FROM matters" | psql)" "Sharma v. Gupta"
check "pgvector restored" "$(echo "SELECT count(*) FROM pg_extension WHERE extname = 'vector'" | psql)" "1"
check "file restored" "$($COMPOSE run --rm --no-deps -T files cat /uploads/sharma-v-gupta/plaint.pdf)" "%PDF-1.7 test"

echo "== 4. A damaged archive is refused, and changes nothing"
head -c 2000 "$archive" > "$work/damaged.tar.gpg"
if scripts/restore.sh --yes "$work/damaged.tar.gpg" >/dev/null 2>&1; then echo "FAIL: a damaged archive was restored"; fail=1
else echo "ok: damaged archive refused"; fi
check "data intact after the refusal" "$(echo "SELECT count(*) FROM users" | psql)" "1"

exit "$fail"
