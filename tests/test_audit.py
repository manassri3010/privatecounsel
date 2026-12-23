"""The audit log (#82, decision 019): what is recorded, that it's insert-only, and who can read it."""

from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

import app.main
from app import admin, audit
from fakes import FakeEmbedder, add_document, make_pdf
from test_ask import fake_llm

PASSWORD = "correct horse battery"
ALICE = "alice@firm.example"
BOSS = "admin@firm.example"
MATTER = "sharma-v-gupta"
QUESTION = "What is the notice period?"


@pytest.fixture
def firm(conn, tmp_path):
    embedder = FakeEmbedder()
    app.main.app.dependency_overrides[app.main.get_db] = lambda: conn
    app.main.app.dependency_overrides[app.main.get_embedder] = lambda: embedder
    admin.create_matter(conn, MATTER, "Sharma v. Gupta")
    pdf = make_pdf(tmp_path / "lease.pdf", ["Thirty days' notice."])
    doc = add_document(conn, MATTER, "Lease deed", [("Thirty days' notice.", 4, embedder.embed_query(QUESTION))],
                       path=str(pdf))
    admin.create_user(conn, ALICE, PASSWORD)
    admin.create_user(conn, BOSS, PASSWORD, admin=True)
    admin.add_member(conn, ALICE, MATTER)
    yield doc
    app.main.app.dependency_overrides.clear()


def logged_in(email):
    client = TestClient(app.main.app, base_url="https://testserver")
    assert client.post("/login", json={"email": email, "password": PASSWORD}).status_code == 204
    client.headers["X-CSRF-Token"] = client.get("/me").json()["csrf_token"]
    return client


def log(conn, **filters):
    return audit.entries(conn, **filters)[0]


def test_a_question_is_recorded_with_each_cited_source(conn, firm, monkeypatch):
    fake_llm(monkeypatch, "Thirty days' notice is required [1].")

    assert logged_in(ALICE).post("/ask", json={"question": QUESTION, "matter_id": MATTER}).status_code == 200

    [entry] = log(conn, action="ask")
    assert (entry["user_email"], entry["matter_id"], entry["question"]) == (ALICE, MATTER, QUESTION)
    assert (entry["document_id"], entry["title"], entry["pages"]) == (firm, "Lease deed", [4, 4])


def test_a_question_that_cites_nothing_is_one_entry_without_a_document(conn, firm, monkeypatch):
    fake_llm(monkeypatch, "NOT_FOUND")

    logged_in(ALICE).post("/ask", json={"question": "Who is the judge?", "matter_id": MATTER})

    [entry] = log(conn, action="ask")
    assert entry["question"] == "Who is the judge?" and entry["document_id"] is None and entry["pages"] is None


def test_a_question_is_recorded_even_when_the_model_fails(conn, firm, monkeypatch):
    def broken(*args):
        raise RuntimeError("model down")
    monkeypatch.setattr(app.main, "answer_question", broken)
    alice = logged_in(ALICE)

    with pytest.raises(RuntimeError):
        alice.post("/ask", json={"question": QUESTION, "matter_id": MATTER})

    assert [e["question"] for e in log(conn, action="ask")] == [QUESTION]


def test_opening_a_document_is_recorded(conn, firm):
    assert logged_in(ALICE).get(f"/matters/{MATTER}/documents/{firm}/file").status_code == 200

    [entry] = log(conn, action="open_document")
    assert (entry["user_email"], entry["matter_id"], entry["document_id"], entry["title"]) == (
        ALICE, MATTER, firm, "Lease deed")
    assert entry["pages"] is None and entry["question"] is None


def test_logins_and_failed_logins_are_recorded(conn, firm):
    logged_in(ALICE)
    TestClient(app.main.app, base_url="https://testserver").post(
        "/login", json={"email": "Mallory@Firm.Example", "password": "guessing!!!!"})

    assert [e["user_email"] for e in log(conn, action="login")] == [ALICE]
    assert [e["user_email"] for e in log(conn, action="login_failed")] == ["mallory@firm.example"]


def test_membership_changes_are_recorded_once(conn, firm):
    admin.add_member(conn, ALICE, MATTER)  # already a member: nothing changes, nothing is recorded
    admin.remove_member(conn, ALICE, MATTER)

    entries = log(conn, action="membership_change")
    assert [(e["target_email"], e["change"], e["matter_id"], e["user_email"]) for e in entries] == [
        (ALICE, "removed", MATTER, None), (ALICE, "added", MATTER, None)]


def test_an_outsiders_question_is_not_answered_or_recorded_as_asked(conn, firm, monkeypatch):
    fake_llm(monkeypatch, "Thirty days [1].")
    admin.create_user(conn, "bob@firm.example", PASSWORD)

    assert logged_in("bob@firm.example").post("/ask", json={"question": QUESTION, "matter_id": MATTER}).status_code == 404
    assert log(conn, action="ask") == []


# --- Insert-only

@pytest.mark.parametrize("sql", ["UPDATE audit_log SET question = 'changed'", "DELETE FROM audit_log",
                                 "TRUNCATE audit_log"])
def test_entries_cant_be_changed_or_deleted(conn, firm, sql):
    logged_in(ALICE)

    with pytest.raises(psycopg.errors.RaiseException, match="insert-only"):
        conn.execute(sql)
    assert len(log(conn, action="login")) == 1


def test_purge_deletes_only_old_entries(conn, firm):
    logged_in(ALICE)
    with conn.transaction():  # backdate one entry, as if it were written 100 days ago
        conn.execute("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change")
        conn.execute("UPDATE audit_log SET at = now() - interval '100 days' WHERE action = 'login'")
        conn.execute("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_change")

    assert audit.purge(conn, 90) == 1
    assert log(conn, action="login") == [] and len(log(conn, action="membership_change")) == 1
    with pytest.raises(psycopg.errors.RaiseException):  # the purge setting ended with its transaction
        conn.execute("DELETE FROM audit_log")


# --- GET /admin/audit

def test_admins_read_the_log_newest_first(conn, firm):
    logged_in(ALICE)

    body = logged_in(BOSS).get("/admin/audit").json()

    assert [e["action"] for e in body["entries"]] == ["login", "login", "membership_change"]
    assert body["entries"][1]["user_email"] == ALICE and body["next_before"] is None
    assert set(body["entries"][0]) == {"id", "time", "request_id", "user_email", "matter_id", "action",
                                       "question", "document_id", "title", "pages", "target_email", "change",
                                       "conversation_id", "matter_name", "user_name"}


def test_the_log_is_filtered_by_user_matter_action_and_date(conn, firm):
    logged_in(ALICE)
    boss = logged_in(BOSS)
    now = datetime.now(timezone.utc)

    def actions(**params):
        return [e["action"] for e in boss.get("/admin/audit", params=params).json()["entries"]]

    assert actions(user="ALICE@firm.example") == ["login"]
    assert actions(matter_id=MATTER) == ["membership_change"]
    assert actions(action="login") == ["login", "login"]
    assert actions(since=(now + timedelta(minutes=1)).isoformat()) == []
    assert actions(until=(now - timedelta(minutes=1)).isoformat()) == []
    naive = (now + timedelta(minutes=1)).replace(tzinfo=None).isoformat()  # read as UTC
    assert actions(since=naive) == [] and actions(until=naive) == ["login", "login", "membership_change"]


def test_the_log_is_paginated_by_id(conn, firm):
    for _ in range(4):
        logged_in(ALICE)
    boss = logged_in(BOSS)

    first = boss.get("/admin/audit", params={"limit": 3}).json()
    second = boss.get("/admin/audit", params={"limit": 3, "before": first["next_before"]}).json()

    ids = [e["id"] for e in first["entries"] + second["entries"]]
    assert len(ids) == 6 and ids == sorted(ids, reverse=True) and second["next_before"] is None


def test_a_non_admin_gets_404(firm):
    r = logged_in(ALICE).get("/admin/audit")

    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


def test_the_log_needs_a_login(firm):
    assert TestClient(app.main.app, base_url="https://testserver").get("/admin/audit").status_code == 401


def test_too_large_a_page_is_refused(firm):
    assert logged_in(BOSS).get("/admin/audit", params={"limit": 1000}).status_code == 400
