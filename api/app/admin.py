"""Manage users and matters from the command line (#79). There is no sign-up page: a firm's admin adds people.

Usage (inside compose: docker compose exec api python -m app.admin ...):
    python -m app.admin create-user EMAIL [--admin] [--name "Manas S."] [--title associate]
    python -m app.admin set-user EMAIL [--name NAME] [--title TITLE]
    python -m app.admin reset-password EMAIL
    python -m app.admin disable-user EMAIL | enable-user EMAIL
    python -m app.admin create-matter MATTER_ID NAME [--client CLIENT] [--description TEXT]
    python -m app.admin set-matter MATTER_ID [--name NAME] [--client CLIENT] [--description TEXT]
                                             [--status active|on_hold|closed]
    python -m app.admin add-member EMAIL MATTER_ID | remove-member EMAIL MATTER_ID
    python -m app.admin list-users
    python -m app.admin purge-audit DAYS      (deletes audit entries older than DAYS days)

Passwords are asked for at a prompt, never passed as arguments, so they don't end up in shell history or
in the process list.
"""

import argparse
import getpass
import re
import sys

import psycopg

from ingestion import db

from . import audit, passwords
from .config import settings

MATTER_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")  # safe in URLs and file paths, like "public-corpus"


class AdminError(Exception):
    """A request that can't be done, with a message for the admin."""


def normalise_email(email):
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise AdminError(f"Not an email address: {email!r}")
    return email


def _user_id(conn, email):
    row = conn.execute("SELECT id FROM users WHERE email = %s", (normalise_email(email),)).fetchone()
    if row is None:
        raise AdminError(f"No user {email}")
    return row[0]


def _require_matter(conn, matter_id):
    if conn.execute("SELECT 1 FROM matters WHERE id = %s", (matter_id,)).fetchone() is None:
        raise AdminError(f"No matter {matter_id}")


def _checked(password):
    if reason := passwords.check_strength(password):
        raise AdminError(reason)
    return passwords.hash_password(password)


def create_user(conn, email, password, admin=False, name=None, title=None):
    email = normalise_email(email)
    try:
        return conn.execute(
            "INSERT INTO users (email, password_hash, is_admin, name, title) VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (email, _checked(password), admin, _optional(name), _optional(title))).fetchone()[0]
    except psycopg.errors.UniqueViolation:
        raise AdminError(f"{email} already has an account") from None


def _optional(text):
    """None for a missing or blank value: the UI then shows the email, or no label."""
    return (text or "").strip() or None


def set_user(conn, email, name=None, title=None):
    """Changes a user's display name or label. An empty string clears it."""
    user_id = _user_id(conn, email)
    for column, value in (("name", name), ("title", title)):
        if value is not None:
            conn.execute(f"UPDATE users SET {column} = %s WHERE id = %s", (_optional(value), user_id))


def reset_password(conn, email, password):
    """Sets a new password and logs the user out everywhere, so a stolen session ends with the old password."""
    user_id = _user_id(conn, email)
    conn.execute("UPDATE users SET password_hash = %s WHERE id = %s", (_checked(password), user_id))
    conn.execute("DELETE FROM sessions WHERE user_id = %s", (user_id,))


def set_disabled(conn, email, disabled):
    """Disabling also deletes the user's sessions, so they're logged out at once (decision 017)."""
    user_id = _user_id(conn, email)
    conn.execute("UPDATE users SET disabled = %s WHERE id = %s", (disabled, user_id))
    if disabled:
        conn.execute("DELETE FROM sessions WHERE user_id = %s", (user_id,))


def create_matter(conn, matter_id, name, client=None, description=None):
    if not MATTER_ID.fullmatch(matter_id):
        raise AdminError("A matter ID is lower-case letters, digits and hyphens, e.g. 'kapoor-v-mehta-2026'")
    if not name.strip():
        raise AdminError("Give the matter a name")
    try:
        conn.execute("INSERT INTO matters (id, name, client, description) VALUES (%s, %s, %s, %s)",
                     (matter_id, name.strip(), _optional(client), _optional(description)))
    except psycopg.errors.UniqueViolation:
        raise AdminError(f"Matter {matter_id} already exists") from None


def set_matter(conn, matter_id, name=None, client=None, description=None, status=None):
    _require_matter(conn, matter_id)
    if name is not None and not name.strip():
        raise AdminError("A matter needs a name")
    if status is not None and status not in ("active", "on_hold", "closed"):
        raise AdminError("The status is active, on_hold or closed")
    for column, value in (("name", name and name.strip()), ("client", client), ("description", description),
                          ("status", status)):
        if value is not None:
            conn.execute(f"UPDATE matters SET {column} = %s WHERE id = %s",
                         (value if column in ("name", "status") else _optional(value), matter_id))


def add_member(conn, email, matter_id):
    user_id = _user_id(conn, email)
    _require_matter(conn, matter_id)
    added = conn.execute("INSERT INTO matter_members (user_id, matter_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                         (user_id, matter_id)).rowcount
    if added:
        # By the command line, so there's no user: user_email is null (docs/api.md, audit log).
        audit.record(conn, "membership_change", None, matter_id, target_email=normalise_email(email),
                     change="added")


def remove_member(conn, email, matter_id):
    user_id = _user_id(conn, email)
    _require_matter(conn, matter_id)
    removed = conn.execute("DELETE FROM matter_members WHERE user_id = %s AND matter_id = %s",
                           (user_id, matter_id)).rowcount
    if removed:
        audit.record(conn, "membership_change", None, matter_id, target_email=normalise_email(email),
                     change="removed")


def list_users(conn):
    """(email, is_admin, disabled, [matter IDs]) for every user, by email."""
    return [(email, admin, disabled, list(matters)) for email, admin, disabled, matters in conn.execute(
        """SELECT u.email, u.is_admin, u.disabled,
                  coalesce(array_agg(m.matter_id ORDER BY m.matter_id) FILTER (WHERE m.matter_id IS NOT NULL), '{}')
           FROM users u LEFT JOIN matter_members m ON m.user_id = u.id
           GROUP BY u.id ORDER BY u.email""")]


def prompt_password():
    first = getpass.getpass("New password: ")
    if first != getpass.getpass("Same password again: "):
        raise AdminError("The two passwords differ")
    return first


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m app.admin", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create-user")
    create.add_argument("email")
    create.add_argument("--admin", action="store_true", help="may see the audit log and manage users")
    create.add_argument("--name", help='shown in the UI, e.g. "Manas S."; the email is shown without one')
    create.add_argument("--title", help='a label shown next to the name, e.g. associate; grants nothing')
    set_user_cmd = commands.add_parser("set-user", help="change a user's name or label")
    set_user_cmd.add_argument("email")
    set_user_cmd.add_argument("--name")
    set_user_cmd.add_argument("--title")
    for name in ("reset-password", "disable-user", "enable-user"):
        commands.add_parser(name).add_argument("email")
    matter = commands.add_parser("create-matter")
    matter.add_argument("matter_id")
    matter.add_argument("name")
    matter.add_argument("--client")
    matter.add_argument("--description")
    set_matter_cmd = commands.add_parser("set-matter", help="change a matter's details or status")
    set_matter_cmd.add_argument("matter_id")
    set_matter_cmd.add_argument("--name")
    set_matter_cmd.add_argument("--client")
    set_matter_cmd.add_argument("--description")
    set_matter_cmd.add_argument("--status", choices=["active", "on_hold", "closed"])
    for name in ("add-member", "remove-member"):
        member = commands.add_parser(name)
        member.add_argument("email")
        member.add_argument("matter_id")
    commands.add_parser("list-users")
    purge = commands.add_parser("purge-audit", help="delete audit entries older than DAYS days (decision 019)")
    purge.add_argument("days", type=int)
    args = parser.parse_args(argv)

    conn = db.connect(settings.database_url or None)
    db.migrate(conn)
    try:
        match args.command:
            case "create-user":
                create_user(conn, args.email, prompt_password(), admin=args.admin, name=args.name, title=args.title)
            case "set-user":
                set_user(conn, args.email, args.name, args.title)
            case "reset-password":
                reset_password(conn, args.email, prompt_password())
            case "disable-user" | "enable-user":
                set_disabled(conn, args.email, args.command == "disable-user")
            case "create-matter":
                create_matter(conn, args.matter_id, args.name, args.client, args.description)
            case "set-matter":
                set_matter(conn, args.matter_id, args.name, args.client, args.description, args.status)
            case "add-member":
                add_member(conn, args.email, args.matter_id)
            case "remove-member":
                remove_member(conn, args.email, args.matter_id)
            case "list-users":
                for email, admin, disabled, matters in list_users(conn):
                    flags = " (admin)" * admin + " (disabled)" * disabled
                    print(f"{email}{flags}: {', '.join(matters) or 'no matters'}")
                return
            case "purge-audit":
                if args.days < 1:
                    raise AdminError("DAYS must be at least 1")
                print(f"Deleted {audit.purge(conn, args.days)} audit entries older than {args.days} days.")
                return
    except AdminError as e:
        sys.exit(f"Error: {e}")
    print("Done.")


if __name__ == "__main__":
    main()
