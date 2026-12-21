"""Users, matters and memberships (#79): password hashing, the admin commands and migration 002."""

import psycopg
import pytest

from app import admin, passwords
from ingestion import db

GOOD = "correct horse battery"


# --- Passwords (no database needed) ---

def test_a_password_is_stored_as_an_argon2id_hash_that_verifies():
    stored = passwords.hash_password(GOOD)
    assert stored.startswith("$argon2id$") and GOOD not in stored
    assert passwords.verify_password(stored, GOOD)
    assert not passwords.verify_password(stored, GOOD + "!")


def test_the_same_password_hashes_differently_each_time():  # a random salt per hash
    assert passwords.hash_password(GOOD) != passwords.hash_password(GOOD)


def test_a_malformed_hash_is_no_match_not_an_error():
    assert not passwords.verify_password("not-a-hash", GOOD)


def test_short_passwords_are_refused():
    assert passwords.check_strength("short") and passwords.check_strength(GOOD) is None


@pytest.mark.parametrize("email", ["no-at-sign", "a@b", "two@@x.in", " "])
def test_bad_email_addresses_are_refused(email):
    with pytest.raises(admin.AdminError):
        admin.normalise_email(email)


# --- Admin commands (PostgreSQL) ---

def test_create_user_lowercases_the_email_and_hashes_the_password(conn):
    admin.create_user(conn, "  Priya@Firm.IN ", GOOD)
    email, stored, is_admin = conn.execute("SELECT email, password_hash, is_admin FROM users").fetchone()
    assert email == "priya@firm.in" and passwords.verify_password(stored, GOOD) and not is_admin


def test_one_account_per_email_whatever_its_case(conn):
    admin.create_user(conn, "priya@firm.in", GOOD)
    with pytest.raises(admin.AdminError, match="already has an account"):
        admin.create_user(conn, "PRIYA@firm.in", GOOD)


def test_a_short_password_is_refused_and_no_user_is_made(conn):
    with pytest.raises(admin.AdminError, match="at least 12"):
        admin.create_user(conn, "priya@firm.in", "short")
    assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 0


def test_the_database_refuses_an_email_that_isnt_lower_case(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO users (email, password_hash) VALUES ('Priya@firm.in', 'x')")


def test_membership_disabling_and_password_reset(conn):
    admin.create_user(conn, "priya@firm.in", GOOD)
    admin.create_user(conn, "boss@firm.in", GOOD, admin=True)
    admin.create_matter(conn, "kapoor-v-mehta", "Kapoor v. Mehta (2026)")
    admin.add_member(conn, "priya@firm.in", "kapoor-v-mehta")
    admin.add_member(conn, "priya@firm.in", "kapoor-v-mehta")  # adding twice is harmless
    admin.set_disabled(conn, "boss@firm.in", True)
    assert admin.list_users(conn) == [("boss@firm.in", True, True, []),
                                      ("priya@firm.in", False, False, ["kapoor-v-mehta"])]

    admin.remove_member(conn, "priya@firm.in", "kapoor-v-mehta")
    admin.reset_password(conn, "priya@firm.in", "a different long one")
    stored = conn.execute("SELECT password_hash FROM users WHERE email = 'priya@firm.in'").fetchone()[0]
    assert admin.list_users(conn)[1][3] == [] and passwords.verify_password(stored, "a different long one")


@pytest.mark.parametrize("call", [lambda c: admin.add_member(c, "nobody@firm.in", "public-corpus"),
                                  lambda c: admin.add_member(c, "priya@firm.in", "no-such-matter"),
                                  lambda c: admin.set_disabled(c, "nobody@firm.in", True)])
def test_unknown_users_and_matters_are_reported(conn, call):
    admin.create_user(conn, "priya@firm.in", GOOD)
    with pytest.raises(admin.AdminError, match="^No "):
        call(conn)


@pytest.mark.parametrize("matter_id", ["Has Capitals", "../etc", "", "-leading-hyphen"])
def test_matter_ids_are_safe_in_urls_and_paths(conn, matter_id):
    with pytest.raises(admin.AdminError):
        admin.create_matter(conn, matter_id, "A matter")


def test_the_command_line_asks_for_the_password_twice(conn, monkeypatch, capsys):
    monkeypatch.setattr(db, "connect", lambda url=None: conn)
    answers = iter([GOOD, GOOD + " typo"])
    monkeypatch.setattr(admin.getpass, "getpass", lambda prompt: next(answers))
    with pytest.raises(SystemExit, match="differ"):
        admin.main(["create-user", "priya@firm.in"])

    answers = iter([GOOD, GOOD])
    admin.main(["create-user", "priya@firm.in", "--admin"])
    admin.main(["list-users"])
    assert "priya@firm.in (admin): no matters" in capsys.readouterr().out


# --- Migration 002 on a database that already has documents ---

def test_existing_matters_become_matters_and_documents_must_name_one(empty_conn, tmp_path, monkeypatch):
    only_001 = tmp_path / "migrations"
    only_001.mkdir()
    (only_001 / "001_initial.sql").write_text((db.MIGRATIONS / "001_initial.sql").read_text())
    monkeypatch.setattr(db, "MIGRATIONS", only_001)
    db.migrate(empty_conn)
    empty_conn.execute("""INSERT INTO documents (matter_id, source_key, title, file_path, sha256, pages,
                          embedding_model) VALUES ('public-corpus', 'k', 'An Act', '/x.pdf', 'abc', 3, 'bge')""")

    monkeypatch.undo()
    assert db.migrate(empty_conn)[0] == "002_users_matters.sql"
    assert empty_conn.execute("SELECT id, name FROM matters").fetchall() == [("public-corpus", "public-corpus")]
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        empty_conn.execute("""INSERT INTO documents (matter_id, source_key, title, file_path, sha256, pages,
                              embedding_model) VALUES ('no-such', 'k', 'T', '/y.pdf', 'def', 1, 'bge')""")
