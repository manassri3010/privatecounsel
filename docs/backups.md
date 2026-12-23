# Backups

`scripts/backup.sh` writes one dated archive with everything needed to rebuild the firm's data on a new server. `scripts/restore.sh` puts it back.

## What's in a backup

| In the archive | Not in it, so back it up yourself |
| --- | --- |
| The database (`pg_dump`): users and password hashes, matters, memberships, documents, chunks and embeddings, conversations (decision 025), and the audit log, which holds every question asked (decision 019) | `.env`: the secrets. Keep a copy in the firm's password manager, not next to the backups. |
| The uploaded PDFs (the `uploads` volume) | PDFs added with `python -m ingestion.ingest` from a folder on the server (`data/` by default). The database records their path on the server, so keep that folder too. The public test corpus can be downloaded again instead. |
| `manifest.txt`: the date, the code version, the migrations applied, and a checksum of each part | The model weights. vLLM downloads them again on first start. |

**A backup holds client documents and every user's password hash.** Treat it like the server itself:
- **It's encrypted:** `scripts/backup.sh` refuses to run until `BACKUP_PASSPHRASE_FILE` is set (decision 022).
- **Store it somewhere only the firm controls,** for example an encrypted drive in the office or the firm's own cloud storage in an Indian region.
- **Never store it in a personal account.**

## Making a backup

```bash
scripts/backup.sh
```

This runs while the stack is up. `pg_dump` takes a consistent snapshot without stopping anyone, and the archive goes to `backups/`, which git ignores. The settings can go in `.env` or the environment:

| Setting | Default | What it does |
| --- | --- | --- |
| `BACKUP_DIR` | `backups` | Where archives go. A relative path in `.env` is relative to the repo. |
| `BACKUP_KEEP` | `14` | How many archives to keep. Older ones are deleted. `0` keeps all. |
| `BACKUP_PASSPHRASE_FILE` | **required** | Encrypts the archive with gpg (AES-256), using the passphrase in this file. The archive gets a `.gpg` suffix. Without the passphrase, the backup can't be restored. |

To make the passphrase file:

```bash
openssl rand -hex 32 > ~/.privatecounsel-backup-passphrase
chmod 600 ~/.privatecounsel-backup-passphrase
```

Store a copy of the passphrase in the firm's password manager. If the server is lost, the passphrase is lost with it.

**Encrypted at rest:** every archive is gpg-encrypted with AES-256 before it's written, so a copied backup is unreadable without the passphrase. To check, `gpg --list-packets backups/privatecounsel-*.tar.gpg | head -3` shows `symkey enc packet` with `cipher 9` (AES-256). `scripts/backup.sh --unencrypted` writes a plain archive. Use it only for a disk that is itself encrypted (LUKS, BitLocker, FileVault), and keep that disk locked away.

### Every night, with cron

`crontab -e` as the user that runs Docker, then add this line. It runs at 02:00, server time:

```cron
0 2 * * * cd /opt/privatecounsel && scripts/backup.sh >> backups/backup.log 2>&1
```

A backup on the same disk doesn't survive that disk failing. Copy `backups/` off the server afterwards, for example with `rsync` to another machine, or with the storage provider's own tool.

## Restoring

```bash
scripts/restore.sh backups/privatecounsel-20261222T020000Z.tar.gpg
```

The script:
1. checks that the archive is complete;
2. shows what it holds;
3. asks you to type `restore`;
4. stops the API;
5. replaces the database and the uploaded files;
6. starts the API again.

If any check fails, nothing is changed. Use `--yes` to skip the question in scripts.

**On a new server:**
1. Follow the install guide to the point where the stack is running. Use the same `.env` secrets, or new ones; the restore works with either.
2. Copy the archive and the passphrase file over.
3. Run:

   ```bash
   BACKUP_PASSPHRASE_FILE=~/.privatecounsel-backup-passphrase scripts/restore.sh privatecounsel-....tar.gpg
   ```

**Older backups:** a backup made by older code still restores. The API applies the newer migrations when it starts (decision 015).

**Test a restore** before you need one: once after setup, then every few months. Restore onto a spare machine, log in, and open a document. CI runs the same round trip on every change (`scripts/test-backup-restore.sh`). That test backs up a stack, deletes it, restores into a fresh one, and checks the data.
