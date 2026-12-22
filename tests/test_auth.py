"""Login, sessions, CSRF and the login rate limit (#80, decision 017), against real PostgreSQL."""

import pytest
from fastapi.testclient import TestClient

import app.auth
import app.main
from app import admin
from app.config import settings

PASSWORD = "correct horse battery"
EMAIL = "advocate@firm.example"


@pytest.fixture
def client(conn):
    """HTTPS, so the client sends the Secure session cookie back, as a browser would."""
    app.main.app.dependency_overrides[app.main.get_db] = lambda: conn
    yield TestClient(app.main.app, base_url="https://testserver")
    app.main.app.dependency_overrides.clear()


@pytest.fixture
def user(conn):
    admin.create_user(conn, EMAIL, PASSWORD)
    return EMAIL


def log_in(client, email=EMAIL, password=PASSWORD):
    return client.post("/login", json={"email": email, "password": password})


def logged_in(client):
    assert log_in(client).status_code == 204
    return client.get("/me").json()["csrf_token"]


def error(r):
    return r.status_code, r.json()["error"]["code"]


# --- Logging in and out

def test_login_sets_a_secure_httponly_session_cookie(client, user):
    r = log_in(client)

    assert r.status_code == 204
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("__Host-pc_session=")
    for flag in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):
        assert flag in cookie
    assert "Domain" not in cookie  # a __Host- cookie must not set one


def test_me_gives_the_user_and_the_csrf_token(client, user):
    log_in(client)

    me = client.get("/me").json()

    assert me["email"] == EMAIL and me["is_admin"] is False
    assert len(me["csrf_token"]) >= 32


def test_the_email_is_not_case_sensitive(client, user):
    assert log_in(client, email="  Advocate@Firm.Example ").status_code == 204


@pytest.mark.parametrize("email, password", [(EMAIL, "wrong password!"), ("nobody@firm.example", PASSWORD)])
def test_a_wrong_password_and_an_unknown_email_get_the_same_answer(client, user, email, password):
    r = log_in(client, email, password)

    assert r.status_code == 401
    assert r.json() == {"error": {"code": "invalid_credentials", "message": "The email or password is wrong."}}
    assert "set-cookie" not in r.headers


def test_an_unknown_email_still_checks_a_password_so_it_takes_as_long(client, user, monkeypatch):
    checked = []
    real = app.auth.verify_password
    monkeypatch.setattr(app.auth, "verify_password", lambda h, p: checked.append(h) or real(h, p))

    log_in(client, "nobody@firm.example", PASSWORD)

    assert checked == [app.auth._DUMMY_HASH]


def test_a_disabled_user_cant_log_in_even_with_the_right_password(client, conn, user):
    admin.set_disabled(conn, EMAIL, True)

    assert error(log_in(client)) == (401, "invalid_credentials")


def test_login_must_be_json(client, user):
    # A form on another site can post form data here, but not JSON (that needs CORS, which is never given).
    as_form = client.post("/login", data={"email": EMAIL, "password": PASSWORD})
    # A text/plain form can carry a JSON-looking body: still refused.
    as_text = client.post("/login", content=f'{{"email": "{EMAIL}", "password": "{PASSWORD}"}}',
                          headers={"content-type": "text/plain"})

    for r in (as_form, as_text):
        assert r.status_code in (400, 415) and r.json()["error"]["code"] == "invalid_request"
        assert "set-cookie" not in r.headers


def test_logout_ends_the_session_on_the_server(client, user):
    csrf = logged_in(client)
    cookie = client.cookies.get("__Host-pc_session")

    assert client.post("/logout", headers={"X-CSRF-Token": csrf}).status_code == 204

    assert error(client.get("/me")) == (401, "not_logged_in")
    # The old cookie, replayed, doesn't work either: the session is gone, not just the cookie.
    replay = TestClient(app.main.app, base_url="https://testserver", cookies={"__Host-pc_session": cookie})
    assert error(replay.get("/me")) == (401, "not_logged_in")


def test_a_new_login_ends_the_previous_session(client, conn, user):
    logged_in(client)
    log_in(client)

    assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1


def test_only_a_hash_of_the_token_is_stored(client, conn, user):
    log_in(client)
    token = client.cookies.get("__Host-pc_session")

    stored = conn.execute("SELECT token_hash FROM sessions").fetchone()[0]

    assert token.encode() not in bytes(stored)
    assert bytes(stored) == app.auth._hash(token)


def test_an_outdated_password_hash_is_upgraded_at_login(client, conn, user, monkeypatch):
    before = conn.execute("SELECT password_hash FROM users").fetchone()[0]
    monkeypatch.setattr(app.auth, "needs_rehash", lambda h: True)

    log_in(client)

    after = conn.execute("SELECT password_hash FROM users").fetchone()[0]
    assert after != before and after.startswith("$argon2id$")


# --- What needs a login

@pytest.mark.parametrize("method, path", [
    ("get", "/me"), ("post", "/ask"), ("post", "/logout"), ("get", "/matters/m/documents/1/file")])
def test_endpoints_need_a_login(client, method, path):
    r = getattr(client, method)(path)

    assert error(r) == (401, "not_logged_in")


def test_health_and_the_page_dont_need_a_login(client):
    assert client.get("/").status_code == 200
    assert client.get("/health").status_code in (200, 503)  # 503 only says the pool isn't open in tests


# --- CSRF

@pytest.mark.parametrize("headers", [{}, {"X-CSRF-Token": "not-the-token"}])
def test_a_state_changing_request_without_the_csrf_token_is_refused(client, user, headers):
    logged_in(client)

    r = client.post("/logout", headers=headers)

    assert error(r) == (403, "csrf_failed")
    assert client.get("/me").status_code == 200  # and it didn't log out


def test_the_csrf_token_is_per_session(client, user):
    first = logged_in(client)
    other = TestClient(app.main.app, base_url="https://testserver")
    assert other.post("/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 204

    assert other.get("/me").json()["csrf_token"] != first
    assert error(other.post("/logout", headers={"X-CSRF-Token": first})) == (403, "csrf_failed")


# --- Expiry

def test_a_session_expires_after_the_idle_time(client, conn, user):
    logged_in(client)
    conn.execute("UPDATE sessions SET last_seen_at = now() - make_interval(mins => %s + 1)",
                 (settings.session_idle_minutes,))

    assert error(client.get("/me")) == (401, "not_logged_in")


def test_a_session_expires_after_the_absolute_time_even_if_in_use(client, conn, user):
    logged_in(client)
    conn.execute("UPDATE sessions SET created_at = now() - make_interval(hours => %s, mins => 1)",
                 (settings.session_hours,))

    assert error(client.get("/me")) == (401, "not_logged_in")


def test_using_a_session_keeps_it_alive(client, conn, user):
    logged_in(client)
    conn.execute("UPDATE sessions SET last_seen_at = now() - interval '10 minutes'")

    client.get("/me")

    assert conn.execute("SELECT now() - last_seen_at < interval '1 minute' FROM sessions").fetchone()[0]


def test_disabling_a_user_logs_them_out_at_once(client, conn, user):
    logged_in(client)

    admin.set_disabled(conn, EMAIL, True)

    assert error(client.get("/me")) == (401, "not_logged_in")


def test_resetting_a_password_logs_the_user_out_everywhere(client, conn, user):
    logged_in(client)

    admin.reset_password(conn, EMAIL, "another long password")

    assert error(client.get("/me")) == (401, "not_logged_in")


# --- Rate limit

def fail(client, n, email=EMAIL):
    for _ in range(n):
        assert log_in(client, email, "wrong password!").status_code == 401


def test_after_five_failures_even_the_right_password_must_wait(client, user):
    fail(client, 5)

    r = log_in(client)

    assert error(r) == (429, "rate_limited")
    assert 0 < int(r.headers["Retry-After"]) <= 61
    assert "1 minute" in r.json()["error"]["message"]


def test_an_unknown_email_is_limited_the_same_way(client, user):
    fail(client, 5, "nobody@firm.example")

    assert error(log_in(client, "nobody@firm.example", PASSWORD)) == (429, "rate_limited")


def test_while_waiting_the_password_isnt_checked(client, user, monkeypatch):
    fail(client, 5)
    monkeypatch.setattr(app.auth, "verify_password", lambda h, p: pytest.fail("password checked"))

    assert log_in(client).status_code == 429


def test_the_wait_doubles_with_each_further_failure(client, conn, user):
    fail(client, 5)
    conn.execute("UPDATE login_failures SET at = at - interval '61 seconds'")
    fail(client, 1)  # the sixth failure

    r = log_in(client)

    assert error(r) == (429, "rate_limited")
    assert 61 < int(r.headers["Retry-After"]) <= 121


def test_after_the_wait_the_right_password_works_and_clears_the_count(client, conn, user):
    fail(client, 5)
    conn.execute("UPDATE login_failures SET at = at - interval '61 seconds'")

    assert log_in(client).status_code == 204
    assert conn.execute("SELECT count(*) FROM login_failures WHERE email = %s", (EMAIL,)).fetchone()[0] == 0


def test_failures_older_than_an_hour_dont_count(client, conn, user):
    fail(client, 5)
    conn.execute("UPDATE login_failures SET at = at - interval '61 minutes'")

    assert log_in(client).status_code == 204


def test_many_failures_from_one_address_limit_every_email(client, conn, user):
    for i in range(20):
        fail(client, 1, f"guess{i}@firm.example")

    assert error(log_in(client)) == (429, "rate_limited")


# --- Dev mode

def test_dev_mode_is_refused_for_a_remote_browser(client, user, monkeypatch):
    monkeypatch.setattr(settings, "dev_insecure_cookies", True)

    assert error(log_in(client)) == (403, "dev_mode_local_only")  # TestClient's address is "testclient"


def test_dev_mode_works_over_plain_http_on_this_machine(conn, user, monkeypatch):
    monkeypatch.setattr(settings, "dev_insecure_cookies", True)
    monkeypatch.setattr(app.auth, "LOCAL_CLIENTS", {"testclient"})
    app.main.app.dependency_overrides[app.main.get_db] = lambda: conn
    try:
        http = TestClient(app.main.app, base_url="http://localhost")
        r = log_in(http)
        assert r.status_code == 204
        assert r.headers["set-cookie"].startswith("pc_session=")
        assert "Secure" not in r.headers["set-cookie"]
        assert http.get("/me").status_code == 200
    finally:
        app.main.app.dependency_overrides.clear()


# --- Error shape

def test_every_error_has_the_same_shape(client):
    r = client.get("/no/such/page")

    assert r.status_code == 404
    assert r.json() == {"error": {"code": "not_found", "message": "Not Found"}}
