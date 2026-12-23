"""Per-matter access (#81): every route that takes a matter answers 404 to anyone who isn't a member.

Through real logins against PostgreSQL, so the session and the membership check are the ones in production.
"""

import pytest
from fastapi.testclient import TestClient

import app.main
from app import admin
from fakes import FakeEmbedder, add_document, make_pdf

PASSWORD = "correct horse battery"
ALICE = "alice@firm.example"
BOB = "bob@firm.example"
QUESTION = "What is the notice period?"
NOT_FOUND = (404, "not_found")


@pytest.fixture
def firm(conn, tmp_path, monkeypatch):
    """Alice is a member of sharma-v-gupta, Bob of kapoor-v-mehta. Each matter has one document."""
    embedder = FakeEmbedder()
    app.main.app.dependency_overrides[app.main.get_db] = lambda: conn
    app.main.app.dependency_overrides[app.main.get_embedder] = lambda: embedder
    calls = []
    monkeypatch.setattr(app.main, "answer_question", lambda *a: calls.append(a) or pytest.fail("model called"))
    admin.create_matter(conn, "sharma-v-gupta", "Sharma v. Gupta")
    admin.create_matter(conn, "kapoor-v-mehta", "Kapoor v. Mehta")
    docs = {}
    for matter, title in [("sharma-v-gupta", "Lease deed"), ("kapoor-v-mehta", "Share purchase agreement")]:
        pdf = make_pdf(tmp_path / f"{matter}.pdf", [f"{title}: thirty days' notice."])
        docs[matter] = add_document(conn, matter, title, [("Thirty days' notice.", 1, embedder.embed_query(QUESTION))],
                                    path=str(pdf))
    for email, matter in [(ALICE, "sharma-v-gupta"), (BOB, "kapoor-v-mehta")]:
        admin.create_user(conn, email, PASSWORD)
        admin.add_member(conn, email, matter)
    yield docs
    app.main.app.dependency_overrides.clear()


def logged_in(email):
    client = TestClient(app.main.app, base_url="https://testserver")
    assert client.post("/login", json={"email": email, "password": PASSWORD}).status_code == 204
    client.headers["X-CSRF-Token"] = client.get("/me").json()["csrf_token"]
    return client


def error(r):
    return r.status_code, r.json()["error"]["code"]


def test_matters_lists_only_the_users_own_with_their_document_counts(firm):
    def brief(matters):
        return [(m["id"], m["name"], m["document_count"]) for m in matters]

    assert brief(logged_in(ALICE).get("/matters").json()) == [("sharma-v-gupta", "Sharma v. Gupta", 1)]
    assert brief(logged_in(BOB).get("/matters").json()) == [("kapoor-v-mehta", "Kapoor v. Mehta", 1)]


def test_a_matter_without_documents_is_listed_with_none(conn, firm):
    admin.create_matter(conn, "new-matter", "A new matter")
    admin.add_member(conn, ALICE, "new-matter")

    listed = {m["id"]: m for m in logged_in(ALICE).get("/matters").json()}
    assert (listed["new-matter"]["name"], listed["new-matter"]["document_count"]) == ("A new matter", 0)


def test_a_user_of_no_matter_sees_an_empty_list(conn, firm):
    admin.create_user(conn, "new@firm.example", PASSWORD)

    assert logged_in("new@firm.example").get("/matters").json() == []


def test_documents_lists_a_members_matter(firm):
    docs = logged_in(ALICE).get("/matters/sharma-v-gupta/documents").json()

    assert [(d["id"], d["title"], d["pages"], d["status"]) for d in docs] == [
        (firm["sharma-v-gupta"], "Lease deed", 99, "done")]
    assert docs[0]["uploaded_at"]


def test_a_member_can_open_their_matters_document(firm):
    r = logged_in(ALICE).get(f"/matters/sharma-v-gupta/documents/{firm['sharma-v-gupta']}/file")

    assert r.status_code == 200 and r.content.startswith(b"%PDF")


# --- Another matter: always 404, never a hint that it exists

def test_another_users_matter_is_not_found_on_every_route(firm):
    alice = logged_in(ALICE)
    theirs = firm["kapoor-v-mehta"]

    assert error(alice.get("/matters/kapoor-v-mehta/documents")) == NOT_FOUND
    assert error(alice.get(f"/matters/kapoor-v-mehta/documents/{theirs}/file")) == NOT_FOUND
    assert error(alice.post("/ask", json={"question": QUESTION, "matter_id": "kapoor-v-mehta"})) == NOT_FOUND


def test_a_matter_that_exists_and_one_that_doesnt_get_the_same_answer(firm):
    alice = logged_in(ALICE)

    for path in ["/matters/kapoor-v-mehta/documents", "/matters/no-such-matter/documents"]:
        r = alice.get(path)
        assert r.status_code == 404 and r.json() == {"error": {"code": "not_found", "message": "Matter not found"}}


def test_asking_in_another_matter_never_reaches_search_or_the_model(firm):
    alice = logged_in(ALICE)

    r = alice.post("/ask", json={"question": QUESTION, "matter_id": "kapoor-v-mehta"})

    assert error(r) == NOT_FOUND  # the fixture fails the test if answer_question is called


def test_another_matters_document_cant_be_opened_through_your_own_matter(firm):
    r = logged_in(ALICE).get(f"/matters/sharma-v-gupta/documents/{firm['kapoor-v-mehta']}/file")

    assert error(r) == NOT_FOUND


def test_admins_are_not_members_of_every_matter(conn, firm):
    admin.create_user(conn, "admin@firm.example", PASSWORD, admin=True)
    boss = logged_in("admin@firm.example")

    assert boss.get("/matters").json() == []
    assert error(boss.get("/matters/sharma-v-gupta/documents")) == NOT_FOUND


def test_removing_a_member_takes_away_access_at_once(conn, firm):
    alice = logged_in(ALICE)
    assert alice.get("/matters/sharma-v-gupta/documents").status_code == 200

    admin.remove_member(conn, ALICE, "sharma-v-gupta")

    assert error(alice.get("/matters/sharma-v-gupta/documents")) == NOT_FOUND
    assert alice.get("/matters").json() == []


@pytest.mark.parametrize("method, path", [
    ("GET", "/matters"), ("GET", "/matters/sharma-v-gupta/documents"),
    ("GET", "/matters/sharma-v-gupta/documents/1/file")])
def test_matter_routes_need_a_login(firm, method, path):
    r = TestClient(app.main.app, base_url="https://testserver").request(method, path)

    assert error(r) == (401, "not_logged_in")
