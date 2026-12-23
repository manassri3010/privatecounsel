"""Backups (#94). The full backup and restore runs in CI as scripts/test-backup-restore.sh, against a real
compose stack. These are the checks that need no Docker: restore refuses bad input before changing anything."""

import io
import subprocess
import tarfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
RESTORE = ROOT / "scripts" / "restore.sh"
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())


def restore(*args):
    # COMPOSE points at a command that fails, so any attempt to touch a stack would show up as an error.
    return subprocess.run(["bash", str(RESTORE), *args], capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin:/sbin", "COMPOSE": "false"})


def make_tar(path, files):
    with tarfile.open(path, "w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


def test_the_uploads_volume_is_shared_by_the_api_and_the_backup_helper():
    assert "uploads:/data/uploads" in COMPOSE["services"]["api"]["volumes"]
    assert COMPOSE["services"]["files"]["volumes"] == ["uploads:/uploads"]
    assert "uploads" in COMPOSE["volumes"]


def test_the_backup_helper_never_starts_with_the_stack():
    assert COMPOSE["services"]["files"]["profiles"] == ["tools"]


def test_backups_are_not_committed():
    assert "backups/" in (ROOT / ".gitignore").read_text().splitlines()


def test_restore_needs_an_archive():
    assert restore().returncode == 2
    assert restore("/no/such/file.tar").returncode == 2


def test_restore_refuses_a_tar_that_isnt_a_backup(tmp_path):
    archive = tmp_path / "other.tar"
    make_tar(archive, {"notes.txt": b"hello"})
    r = restore("--yes", str(archive))
    assert r.returncode == 1
    assert "Not a PrivateCounsel backup" in r.stderr


def test_restore_refuses_a_backup_whose_checksums_dont_match(tmp_path):
    archive = tmp_path / "privatecounsel-20261222T000000Z.tar"
    make_tar(archive, {
        "manifest.txt": b"created: 20261222T000000Z\n" + b"0" * 64 + b"  db.dump\n" + b"0" * 64 + b"  uploads.tar.gz\n",
        "db.dump": b"not the dump the manifest describes",
        "uploads.tar.gz": b"",
    })
    r = restore("--yes", str(archive))
    assert r.returncode == 1
    assert "damaged" in r.stderr


def test_an_encrypted_backup_needs_its_passphrase(tmp_path):
    archive = tmp_path / "privatecounsel-20261222T000000Z.tar.gpg"
    archive.write_bytes(b"encrypted")
    r = restore("--yes", str(archive))
    assert r.returncode == 1
    assert "BACKUP_PASSPHRASE_FILE" in r.stderr


def test_a_sound_backup_given_by_a_relative_path_passes_the_checks(tmp_path):
    import hashlib
    dump, uploads = b"dump", b"uploads"
    manifest = (f"created: 20261222T000000Z\n{hashlib.sha256(dump).hexdigest()}  db.dump\n"
                f"{hashlib.sha256(uploads).hexdigest()}  uploads.tar.gz\n").encode()
    make_tar(tmp_path / "b.tar", {"manifest.txt": manifest, "db.dump": dump, "uploads.tar.gz": uploads})
    r = subprocess.run(["bash", str(RESTORE), "--yes", "b.tar"], capture_output=True, text=True, cwd=tmp_path,
                       env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin:/sbin", "COMPOSE": "false"})
    # It gets past every check and stops only at the first compose command, which is "false" here.
    assert "created: 20261222T000000Z" in r.stdout
    assert "damaged" not in r.stderr and "Usage" not in r.stderr


BACKUP = ROOT / "scripts" / "backup.sh"


def backup(*args, **env):
    # COMPOSE is "false": the script must stop before touching a stack, or fail at its first compose command.
    return subprocess.run(["bash", str(BACKUP), *args], capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin:/sbin", "COMPOSE": "false",
                               "BACKUP_PASSPHRASE_FILE": "", **env})


def test_a_backup_without_a_passphrase_is_refused_before_anything_runs():
    r = backup()

    assert r.returncode == 1 and "set BACKUP_PASSPHRASE_FILE" in r.stderr and "Dumping" not in r.stdout


def test_an_empty_passphrase_file_is_refused(tmp_path):
    empty = tmp_path / "pass"
    empty.write_text("")

    r = backup(BACKUP_PASSPHRASE_FILE=str(empty))

    assert r.returncode == 1 and "missing or empty" in r.stderr


def test_unencrypted_must_be_asked_for_and_warns(tmp_path):
    r = backup("--unencrypted", BACKUP_DIR=str(tmp_path))

    assert "unencrypted backup" in r.stderr and "Dumping" in r.stdout  # it went on, to the (fake) compose


def test_an_unknown_option_is_refused():
    assert backup("--encrypt").returncode == 2
