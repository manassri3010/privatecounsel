import os
import uuid

import psycopg
import pytest

from app.config import settings
from ingestion import db


@pytest.fixture(autouse=True)
def no_upload_worker(monkeypatch):
    """The API's startup starts no background threads in tests (the upload worker, the daily purge): tests
    run their work with run_once."""
    monkeypatch.setattr(settings, "upload_worker", False)
    monkeypatch.setattr(settings, "audit_retention_days", 0)
    monkeypatch.setattr(settings, "conversation_retention_days", 0)


@pytest.fixture
def empty_conn():
    """A connection to real PostgreSQL + pgvector, working in an empty temporary schema dropped afterwards.

    Uses TEST_DATABASE_URL (set in CI) or DATABASE_URL from .env (the docker compose db locally).
    """
    try:
        conn = db.connect(os.environ.get("TEST_DATABASE_URL"))
    except psycopg.OperationalError as e:
        pytest.skip(f"PostgreSQL not reachable: {e}")
    schema = f"pytest_{uuid.uuid4().hex[:8]}"
    conn.execute(f"CREATE SCHEMA {schema}")
    conn.execute(f"SET search_path TO {schema}, public")  # public holds the vector type
    yield conn
    conn.execute(f"DROP SCHEMA {schema} CASCADE")
    conn.close()


@pytest.fixture
def conn(empty_conn):
    """The same, with every migration applied."""
    db.migrate(empty_conn)
    return empty_conn
