"""Login sessions, CSRF and the login rate limit (#80, decision 017).

- **Sessions** live in Postgres (sessions table). The browser holds a random token in an HttpOnly cookie,
  and the database only its SHA-256. A session ends after SESSION_IDLE_MINUTES without a request, or
  SESSION_HOURS after login, whichever comes first, and at once when its user is disabled.
- **CSRF:** the cookie is SameSite=Lax, and every POST, PUT, PATCH or DELETE must also carry the session's
  own token in an X-CSRF-Token header. The page reads that token from GET /me. Another site can make the
  browser send the cookie, but it can't read the token, so it can't send the header.
- **Rate limit:** failed logins are counted per email and per IP address. After FREE_FAILURES for one email
  (or FREE_FAILURES_PER_IP from one address) within an hour, each further try has to wait: 1 minute, then
  2, 4 ... up to 30. While waiting, the password isn't even checked.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass

from fastapi import Request

from . import audit
from .config import settings
from .passwords import hash_password, needs_rehash, verify_password

SECURE_COOKIE = "__Host-pc_session"  # __Host-: the browser only accepts it Secure, for this host, on path /
DEV_COOKIE = "pc_session"            # dev mode only: a __Host- cookie must be Secure
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
LOCAL_CLIENTS = {"127.0.0.1", "::1"}
FAILURE_WINDOW = "1 hour"
FREE_FAILURES = 5
FREE_FAILURES_PER_IP = 20
MAX_WAIT_SECONDS = 30 * 60
TOUCH_EVERY_SECONDS = 60  # last_seen_at is updated at most once a minute, not on every request

# Checked against when the email has no account, so that a failed login takes the same time either way.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


class ApiError(Exception):
    """An error answered as {"error": {"code", "message"}} (docs/api.md)."""

    def __init__(self, status, code, message, headers=None):
        super().__init__(message)
        self.status, self.code, self.message, self.headers = status, code, message, headers


@dataclass
class Session:
    user_id: int
    email: str
    is_admin: bool
    csrf_token: str


def cookie_name():
    return DEV_COOKIE if settings.dev_insecure_cookies else SECURE_COOKIE


def _hash(token):
    return hashlib.sha256(token.encode()).digest()


def wait_seconds(conn, column, value, free):
    """How long this email or IP must wait before its next try: 0 if it may try now."""
    assert column in ("email", "ip")
    failures, since_last = conn.execute(
        f"""SELECT count(*), extract(epoch FROM now() - max(at)) FROM login_failures
            WHERE {column} = %s AND at > now() - interval '{FAILURE_WINDOW}'""", (value,)).fetchone()
    if failures < free:
        return 0
    wait = min(60 * 2 ** (failures - free), MAX_WAIT_SECONDS)
    return max(0, int(wait - float(since_last)) + 1)


def log_in(conn, email, password, ip):
    """Checks the password and starts a session. Returns (token, Session); raises ApiError on failure."""
    email = email.strip().lower()
    wait = max(wait_seconds(conn, "email", email, FREE_FAILURES),
               wait_seconds(conn, "ip", ip, FREE_FAILURES_PER_IP))
    if wait:
        minutes = -(-wait // 60)
        raise ApiError(429, "rate_limited",
                       f"Too many failed logins. Try again in {minutes} minute{'s' if minutes > 1 else ''}.",
                       headers={"Retry-After": str(wait)})

    row = conn.execute("SELECT id, password_hash, is_admin, disabled FROM users WHERE email = %s",
                       (email,)).fetchone()
    # The password is checked even when there's no account, or it's disabled, so all three take as long.
    matches = verify_password(row[1] if row else _DUMMY_HASH, password)
    if not (row and matches and not row[3]):
        conn.execute("INSERT INTO login_failures (email, ip) VALUES (%s, %s)", (email, ip))
        audit.record(conn, "login_failed", email)
        raise ApiError(401, "invalid_credentials", "The email or password is wrong.")

    user_id, password_hash, is_admin, _ = row
    if needs_rehash(password_hash):
        conn.execute("UPDATE users SET password_hash = %s WHERE id = %s", (hash_password(password), user_id))
    conn.execute("DELETE FROM login_failures WHERE email = %s", (email,))
    # Housekeeping, cheap enough to do on each login: expired sessions and old failures.
    conn.execute(f"DELETE FROM login_failures WHERE at < now() - interval '{FAILURE_WINDOW}'")
    conn.execute("""DELETE FROM sessions WHERE last_seen_at < now() - make_interval(mins => %s)
                    OR created_at < now() - make_interval(hours => %s)""",
                 (settings.session_idle_minutes, settings.session_hours))

    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token_hash, user_id, csrf_token) VALUES (%s, %s, %s)",
                 (_hash(token), user_id, csrf))
    audit.record(conn, "login", email)
    return token, Session(user_id, email, is_admin, csrf)


def find_session(conn, token):
    """The live session for this cookie token, or None if it's unknown, expired or its user is disabled."""
    row = conn.execute(
        """SELECT s.user_id, u.email, u.is_admin, s.csrf_token,
                  s.last_seen_at < now() - make_interval(secs => %s)
           FROM sessions s JOIN users u ON u.id = s.user_id
           WHERE s.token_hash = %s AND NOT u.disabled
             AND s.last_seen_at > now() - make_interval(mins => %s)
             AND s.created_at > now() - make_interval(hours => %s)""",
        (TOUCH_EVERY_SECONDS, _hash(token), settings.session_idle_minutes, settings.session_hours)).fetchone()
    if row is None:
        return None
    if row[4]:
        conn.execute("UPDATE sessions SET last_seen_at = now() WHERE token_hash = %s", (_hash(token),))
    return Session(*row[:4])


def end_session(conn, token):
    conn.execute("DELETE FROM sessions WHERE token_hash = %s", (_hash(token),))


def check_dev_mode(request: Request):
    """Dev mode sends the cookie without Secure, so it's only allowed for a browser on this machine."""
    if settings.dev_insecure_cookies and (request.client is None or request.client.host not in LOCAL_CLIENTS):
        raise ApiError(403, "dev_mode_local_only",
                       "DEV_INSECURE_COOKIES is on, so logins are accepted only from this machine.")


def require_member(conn, session, matter_id):
    """404, not 403, unless the user is a member of the matter (#81): a matter's ID is itself private, so
    a matter that exists and one that doesn't get the same answer. Admins are no exception: an admin adds
    themselves to a matter (python -m app.admin add-member) to see it."""
    if conn.execute("SELECT 1 FROM matter_members WHERE user_id = %s AND matter_id = %s",
                    (session.user_id, matter_id)).fetchone() is None:
        raise ApiError(404, "not_found", "Matter not found")


def require_session(request: Request, conn):
    """The logged-in session, with the CSRF header checked on state-changing requests."""
    token = request.cookies.get(cookie_name())
    session = find_session(conn, token) if token else None
    if session is None:
        raise ApiError(401, "not_logged_in", "Log in to continue.")
    if request.method in UNSAFE_METHODS:
        sent = request.headers.get("X-CSRF-Token", "")
        if not hmac.compare_digest(sent.encode(), session.csrf_token.encode()):
            raise ApiError(403, "csrf_failed", "The request was missing its security token. Reload the page.")
    return session
