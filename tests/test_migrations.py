"""Numbered SQL migrations (ingestion/db.py, decision 015): applied once each, in order, at API start (#78)."""

import re

import psycopg
import pytest
from fastapi.testclient import TestClient

import app.main
from ingestion import db
from test_health import FakePool


def tables(conn):
    return {r[0] for r in conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")}


def applied(conn):
    return [r[0] for r in conn.execute("SELECT name FROM schema_migrations ORDER BY name")]


def write(directory, files):
    for name, sql in files.items():
        (directory / name).write_text(sql)


# --- The migration files themselves (no database needed) ---

def test_migrations_are_numbered_from_001_without_gaps():
    names = [f.name for f in db.migration_files()]
    assert names[0] == "001_initial.sql"
    assert all(re.fullmatch(r"\d{3}_[a-z0-9_]+\.sql", n) for n in names), names
    assert [int(n[:3]) for n in names] == list(range(1, len(names) + 1))


def test_two_migrations_with_one_number_are_refused(tmp_path, monkeypatch):
    write(tmp_path, {"001_a.sql": "", "001_b.sql": ""})
    monkeypatch.setattr(db, "MIGRATIONS", tmp_path)
    with pytest.raises(RuntimeError, match="share a number"):
        db.migration_files()


# --- Against PostgreSQL ---

def test_an_empty_database_gets_every_migration_then_nothing_more(empty_conn):
    assert db.migrate(empty_conn) == [f.name for f in db.migration_files()]
    assert {"documents", "chunks", "schema_migrations"} <= tables(empty_conn)
    assert db.migrate(empty_conn) == []


def test_a_database_made_before_migrations_keeps_its_data(empty_conn):
    # Before #78, ingest ran schema.sql directly: the same SQL as 001, with no record of it.
    empty_conn.execute((db.MIGRATIONS / "001_initial.sql").read_text())
    empty_conn.execute("""INSERT INTO documents (matter_id, source_key, title, file_path, sha256, pages,
                          embedding_model) VALUES ('m', 'k', 'An Act', '/x.pdf', 'abc', 3, 'bge')""")
    assert db.migrate(empty_conn)[0] == "001_initial.sql"
    assert empty_conn.execute("SELECT title FROM documents").fetchall() == [("An Act",)]


def test_a_failed_migration_is_rolled_back_and_stops_the_rest(empty_conn, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "MIGRATIONS", tmp_path)
    write(tmp_path, {"001_a.sql": "CREATE TABLE a (x int);",
                     "002_b.sql": "CREATE TABLE b (x int); SELECT no_such_function();",
                     "003_c.sql": "CREATE TABLE c (x int);"})
    with pytest.raises(psycopg.errors.UndefinedFunction):
        db.migrate(empty_conn)
    assert applied(empty_conn) == ["001_a.sql"]
    assert "a" in tables(empty_conn) and not {"b", "c"} & tables(empty_conn)  # b's CREATE was rolled back too

    write(tmp_path, {"002_b.sql": "CREATE TABLE b (x int);"})  # fixed: the next start carries on from 002
    assert db.migrate(empty_conn) == ["002_b.sql", "003_c.sql"]


def test_the_lock_is_released_after_a_failure(empty_conn, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "MIGRATIONS", tmp_path)
    write(tmp_path, {"001_bad.sql": "SELECT no_such_function();"})
    with pytest.raises(psycopg.Error):
        db.migrate(empty_conn)
    locked = empty_conn.execute("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = %s",
                                (db.MIGRATION_LOCK,)).fetchone()[0]
    assert locked == 0


# --- API startup ---

def test_the_api_migrates_before_it_serves(monkeypatch):
    calls = []
    monkeypatch.setattr(app.main, "migrate_on_start", lambda url=None: calls.append(url))
    monkeypatch.setattr(app.main, "open_pool", lambda url=None: calls.append("pool") or FakePool())
    with TestClient(app.main.app) as client:  # "with" runs the startup (lifespan) code
        assert calls == [app.main.settings.database_url or None, "pool"]
        assert client.get("/health").status_code == 200


def test_startup_fails_when_the_database_never_comes_up():
    with pytest.raises(psycopg.OperationalError):
        app.main.migrate_on_start("postgresql://nobody@127.0.0.1:1/none", wait=0)
