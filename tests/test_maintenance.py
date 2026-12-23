"""Daily housekeeping: audit entries past AUDIT_RETENTION_DAYS (decision 022); conversations in test_conversations_api."""

import threading
from contextlib import contextmanager

from app import audit, maintenance
from app.config import settings


def backdate(conn, days):
    with conn.transaction():
        conn.execute("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change")
        conn.execute("UPDATE audit_log SET at = now() - make_interval(days => %s) WHERE question = 'old'", (days,))
        conn.execute("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_change")


def questions(conn):
    return sorted(e["question"] for e in audit.entries(conn, action="ask")[0])


def test_entries_past_the_retention_period_are_deleted(conn, monkeypatch):
    monkeypatch.setattr(settings, "audit_retention_days", 365)
    audit.record(conn, "ask", "a@firm.example", "m", "old")
    audit.record(conn, "ask", "a@firm.example", "m", "recent")
    backdate(conn, 400)

    assert maintenance.run_once(conn) == (1, 0)
    assert questions(conn) == ["recent"]


def test_entries_within_the_period_are_kept(conn, monkeypatch):
    monkeypatch.setattr(settings, "audit_retention_days", 365)
    audit.record(conn, "ask", "a@firm.example", "m", "old")
    backdate(conn, 300)

    assert maintenance.run_once(conn) == (0, 0) and questions(conn) == ["old"]


def test_zero_keeps_entries_for_ever(conn, monkeypatch):
    monkeypatch.setattr(settings, "audit_retention_days", 0)
    audit.record(conn, "ask", "a@firm.example", "m", "old")
    backdate(conn, 5000)

    assert maintenance.run_once(conn) == (0, 0) and questions(conn) == ["old"]


def test_the_default_is_a_year():
    assert type(settings).model_fields["audit_retention_days"].default == 365


def test_the_thread_runs_at_once_then_stops_when_asked(conn, monkeypatch):
    monkeypatch.setattr(settings, "audit_retention_days", 365)
    audit.record(conn, "ask", "a@firm.example", "m", "old")
    backdate(conn, 400)
    ran = threading.Event()

    class Pool:
        @contextmanager
        def connection(self):
            yield conn
            ran.set()

    thread = maintenance.Maintenance(Pool(), every=3600)
    thread.start()
    assert ran.wait(10)
    thread.stop()
    thread.join(timeout=10)

    assert not thread.is_alive() and questions(conn) == []
