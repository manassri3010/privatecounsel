"""Connect to PostgreSQL with pgvector, and bring its tables up to date with numbered migrations.

Usage: python -m ingestion.db migrate
"""

import sys
from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = Path(__file__).with_name("migrations")
# Any fixed number, the same in every process: while one process holds it, others wait to migrate (#78).
MIGRATION_LOCK = 7_801_078


class Settings(BaseSettings):
    # Same .env as the API. Real environment variables win, so CI and Docker can override it.
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = "postgresql://privatecounsel:change-me@localhost:5432/privatecounsel"


def configure(conn):
    """Settings every connection needs: autocommit (transactions are explicit) and the vector type."""
    conn.autocommit = True
    register_vector(conn)


def connect(url=None):
    """Open an autocommit connection (transactions are explicit) that understands the vector type."""
    conn = psycopg.connect(url or Settings().database_url, autocommit=True, connect_timeout=5)
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    register_vector(conn)
    return conn


def ensure_matter(conn, matter_id):
    """Create the matter, named after its ID, if it doesn't exist yet (#79).

    For ingesting from the command line, which names the matter. Uploads (#85) only reach a matter the
    user is a member of, which exists already.
    """
    conn.execute("INSERT INTO matters (id, name) VALUES (%s, %s) ON CONFLICT (id) DO NOTHING",
                 (matter_id, matter_id))


def migration_files():
    """The migrations in order: NNN_name.sql, sorted by number."""
    files = sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))
    numbers = [f.name[:3] for f in files]
    if len(set(numbers)) != len(numbers):
        raise RuntimeError(f"Two migrations share a number in {MIGRATIONS}: {numbers}")
    return files


def migrate(conn):
    """Apply every migration not yet applied, in order, each in its own transaction. Returns their names.

    A migration that fails is rolled back and stops here, so the database is left at the last good one.
    The advisory lock makes the API and an ingest run, starting together, wait for each other.
    """
    conn.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
                        name       text PRIMARY KEY,
                        applied_at timestamptz NOT NULL DEFAULT now())""")
    conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK,))
    try:
        done = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
        applied = []
        for path in migration_files():
            if path.name in done:
                continue
            with conn.transaction():
                conn.execute(path.read_text())
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            applied.append(path.name)
        return applied
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK,))


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args != ["migrate"]:
        sys.exit(__doc__.strip().splitlines()[-1])
    applied = migrate(connect())
    print("\n".join(f"applied {name}" for name in applied) or "Database is up to date.")


if __name__ == "__main__":
    main()
