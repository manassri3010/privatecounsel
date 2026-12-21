"""/health and the connection pool (#83)."""

from contextlib import contextmanager

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout

import app.main
from app.config import settings


class FakePool:
    """Hands out a connection that answers SELECT 1, or fails the way a down database does."""

    def __init__(self, error=None):
        self.error = error

    @contextmanager
    def connection(self, timeout=None):
        if isinstance(self.error, PoolTimeout):
            raise self.error
        yield self

    def execute(self, sql):
        if self.error:
            raise self.error

    def close(self):
        pass


def health():
    return TestClient(app.main.app).get("/health")


def test_health_reports_the_model_and_the_database(monkeypatch):
    monkeypatch.setattr(app.main, "pool", FakePool())
    r = health()
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "database": "ok", "model": settings.llm_model}


@pytest.mark.parametrize("pool", [None, FakePool(PoolTimeout("no connection")),
                                  FakePool(psycopg.OperationalError("server closed the connection"))])
def test_health_is_503_when_the_database_cant_be_reached(monkeypatch, pool):
    monkeypatch.setattr(app.main, "pool", pool)  # None: still starting
    r = health()
    assert r.status_code == 503 and r.json()["database"] == "unreachable"


def test_routes_say_the_api_is_starting_before_the_pool_is_open(monkeypatch):
    monkeypatch.setattr(app.main, "pool", None)
    r = TestClient(app.main.app).get("/matters/public-corpus/documents/1/file")
    assert r.status_code == 503


def test_startup_opens_the_pool_and_shutdown_closes_it(monkeypatch):
    opened = []

    class Pool(FakePool):
        def close(self):
            opened.append("closed")

    monkeypatch.setattr(app.main, "migrate_on_start", lambda url=None: opened.append("migrated"))
    monkeypatch.setattr(app.main, "open_pool", lambda url=None: opened.append("opened") or Pool())
    with TestClient(app.main.app) as client:
        assert client.get("/health").status_code == 200
    assert opened == ["migrated", "opened", "closed"] and app.main.pool is None


def test_pooled_connections_are_autocommit_and_know_the_vector_type(conn):
    # Uses the real database (skipped without it): the pool's configure step on a fresh connection.
    from ingestion import db

    fresh = psycopg.connect(conn.info.dsn, password=conn.info.password)
    try:
        db.configure(fresh)
        assert fresh.autocommit
        assert fresh.execute("SELECT '[1,2,3]'::vector").fetchone()[0].to_list() == [1, 2, 3]
    finally:
        fresh.close()
