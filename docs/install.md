# Installing PrivateCounsel on a GPU server

This guide takes a fresh GPU server to a working PrivateCounsel: the model served, an admin account, a matter, and a first question answered with citations. Most of the time goes on downloads. The goal is under an hour, and #96 times it on a fresh server.

> **Not built yet.** Two steps below depend on issues still open, and each is marked where it appears:
> - **HTTPS (#92):** until it lands, reach PrivateCounsel through an SSH tunnel and keep port 8080 closed (step 7);
> - **upload (#85).**

## What you need

| | Minimum | Tested on |
| --- | --- | --- |
| GPU | NVIDIA, 24 GB of memory | NVIDIA L4 24 GB (E2E Networks) |
| NVIDIA driver | 580 or later; older drivers work with the CUDA 12.9 image (step 4) | 570.133.20 |
| Operating system | 64-bit Linux | Ubuntu 22.04 |
| RAM | 16 GB | |
| Disk | 50 GB free | |
| Network | Outbound HTTPS, to download the images and the model (about 20 GB in all) | |

Run every command below on the server, as a user with `sudo`.

## 1. NVIDIA driver

Many GPU cloud images come with the driver installed. Check:

```bash
nvidia-smi
```

If it prints a table with the GPU and a driver version, go to step 2. If it's missing, on Ubuntu:

```bash
sudo ubuntu-drivers install
sudo reboot
```

## 2. Docker

Docker's own install script, from [docs.docker.com](https://docs.docker.com/engine/install/ubuntu/#install-using-the-convenience-script), installs Docker Engine and Docker Compose:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"    # run docker without sudo; log out and back in for it to apply
```

## 3. NVIDIA Container Toolkit

This lets containers use the GPU. The commands are from [NVIDIA's install guide](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html):

```bash
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
  | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
  | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
docker run --rm --gpus all ubuntu nvidia-smi    # the same table as step 1, from inside a container
```

## 4. The code and its settings

```bash
sudo git clone https://github.com/manassri3010/privatecounsel.git /opt/privatecounsel
sudo chown -R "$USER" /opt/privatecounsel
cd /opt/privatecounsel
cp .env.example .env
PG=$(openssl rand -hex 24); sed -i.bak -e "s/^VLLM_API_KEY=change-me$/VLLM_API_KEY=$(openssl rand -hex 32)/" \
  -e "s/change-me/$PG/g" .env && rm .env.bak
chmod 600 .env
```

The `sed` line replaces each `change-me` in `.env` with a random secret. The stack refuses to start while one is left.

**`.env` holds the server's secrets.** Keep a copy in the firm's password manager, because backups don't include it (see [backups](backups.md)).

**Settings to check in `.env`:**
- **`LLM_MODEL`** is `Qwen/Qwen3-8B-AWQ` (decision 016). Leave it unless you have a reason to change it.
- **`VLLM_TAG`:** if `nvidia-smi` shows a driver older than 580, set `VLLM_TAG=v0.32.0-cu129`.
- **`HF_TOKEN`** is optional. The model isn't gated, and a token only raises Hugging Face's download rate limits.

## 5. Preflight

```bash
scripts/preflight.sh
```

It checks the driver, the GPU's memory, Docker, Compose, the NVIDIA runtime, disk space, port 8080 and the secrets in `.env`. It changes nothing.
- **Each `FAIL`** comes with the fix. Run the script again until it prints `Ready`.
- **A `warn`** may be fine; read its note.

## 6. Start

```bash
docker compose --profile gpu up -d
docker compose ps
```

The first start downloads the vLLM image (about 10 GB) and the model (about 6 GB), so it takes 10–20 minutes. The api and the database are up within a minute. vLLM shows `health: starting` until the model is loaded, then `healthy`. To watch it:

```bash
docker compose logs -f vllm      # Ctrl-C stops watching, not the service
curl http://localhost:8080/health
```

`/health` answers `"status": "ok"` once the API can reach the database. Questions need vLLM to be `healthy` too.

All three services restart by themselves if they stop or the server reboots.

## 7. Network access and HTTPS

> **Not built yet (#92).** Two modes are planned:
> - **A public domain name,** with a certificate from Let's Encrypt.
> - **Office network only,** with Caddy's own certificate authority. You install its root certificate on each office machine.
>
> This section will say how to choose between them and set each one up.

Until then, don't open port 8080 to the network. The API serves plain HTTP, and the login cookie is `Secure`, so a browser won't keep it over `http://<server>:8080` anyway.

Reach the server through an SSH tunnel instead. On your own machine:

```bash
ssh -N -L 8080:localhost:8080 you@<server>
```

Then open <http://localhost:8080> in Chrome or Firefox. Both treat `localhost` as secure and accept the login cookie; Safari doesn't. The tunnel is encrypted by SSH.

Keep port 8080 closed in the provider's firewall or security group. Docker publishes ports past `ufw`, so `ufw` alone doesn't close it. Check from another machine that `http://<server>:8080` doesn't answer.

## 8. First admin and matter

There's no sign-up page. An admin adds people and matters from the command line. Each person sees only the matters they're a member of (#81), admins included, so the admin is added to the matter too.

```bash
docker compose exec api python -m app.admin create-user admin@firm.example --admin --name "Priya K." --title partner
                                                     # asks for a password, 12+ characters
docker compose exec api python -m app.admin create-matter sharma-v-gupta "Sharma v. Gupta (2026)" --client "Sharma Traders"
docker compose exec api python -m app.admin add-member admin@firm.example sharma-v-gupta
docker compose exec api python -m app.admin list-users
```

Matter IDs use lower-case letters, digits and hyphens. The name is what people see.

`--name` is shown in the UI instead of the email, and `--title` is a label next to it; it grants nothing. Change either later with `set-user EMAIL --name ... --title ...`. Once logged in, an admin can also create matters and add or remove people from the web UI, in the matters they belong to. `set-matter` changes a matter's client, description or status (`active`, `on_hold` or `closed`).

Admins can read the audit log of questions asked, documents opened and logins at `GET /admin/audit` (docs/api.md). Entries are kept for `AUDIT_RETENTION_DAYS` (365 by default), then deleted by the API once a day. Set `0` in `.env` to keep them for ever, or a larger number if the firm's own rules need it (decision 022).

Each user's conversations are kept for `CONVERSATION_RETENTION_DAYS` (90 by default) after their last message, then deleted the same way. Users can delete their own sooner. A deleted conversation's questions stay in the audit log for its own period (decision 025).

## 9. Add documents

Upload PDFs to a matter through the API (`POST /matters/{matter_id}/documents`, docs/api.md). The upload page in the UI comes with #88. Until then, with the cookie jar from the curl example in step 10:

```bash
curl -s -b jar -H "X-CSRF-Token: $CSRF" -F "file=@Lease deed.pdf" localhost:8080/matters/sharma-v-gupta/documents
```

- **Limits:** PDFs only, checked by content, up to `UPLOAD_MAX_MB` (50 MB by default). Password-protected PDFs are refused: remove the password first.
- **In the background:** each upload is read, OCR'd if scanned, and embedded by the API while you wait. A scanned page takes a few seconds on the CPU. `GET /matters/{matter_id}/uploads/{upload_id}` shows how far it has got.
- **Stored** in the `uploads` volume, which `scripts/backup.sh` backs up.

## 10. Ask a question

Open <http://localhost:8080> through the tunnel (step 7). Log in with the admin's email and password from step 8, type the matter ID, and ask. Each `[1]` in the answer links to the cited page of the PDF.

- **Sessions:** a session ends after 4 hours idle or 12 hours after login. The page then asks you to log in again and keeps your question.
- **Failed logins:** after 5 for one email, each further try has to wait, from 1 minute up to 30.

From the command line on the server:

```bash
curl -s -c jar localhost:8080/login -H 'content-type: application/json' -d '{"email": "admin@firm.example", "password": "..."}'
CSRF=$(curl -s -b jar localhost:8080/me | python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])')
curl -s -b jar localhost:8080/ask -H 'content-type: application/json' -H "X-CSRF-Token: $CSRF" \
  -d '{"question": "What is the limitation period for filing the appeal?", "matter_id": "sharma-v-gupta"}'
rm jar
```

The response format is in the [API reference](api.md).

## 11. Backups

Backups are always encrypted, so make the passphrase file first. `scripts/backup.sh` refuses to run without it:

```bash
openssl rand -hex 32 > ~/.privatecounsel-backup-passphrase
chmod 600 ~/.privatecounsel-backup-passphrase
echo "BACKUP_PASSPHRASE_FILE=$HOME/.privatecounsel-backup-passphrase" >> .env
```

Put a copy of the passphrase in the firm's password manager now. Then add the nightly cron line from [backups](backups.md). That page covers:
- what's included;
- why the archive must be treated as client data;
- where to keep it;
- how to restore onto a new server.

## Updating

```bash
cd /opt/privatecounsel
scripts/backup.sh                       # first, always
git pull
scripts/preflight.sh
docker compose --profile gpu up -d --build
```

The API applies any new database migrations when it starts (decision 015). If one fails, the API doesn't start, and the database stays as it was. Then:
- `docker compose logs api` shows why;
- `scripts/restore.sh` puts back the backup you just made.

## Troubleshooting

| What you see | Why, and the fix |
| --- | --- |
| `Refusing to start: VLLM_API_KEY in .env is empty or still 'change-me'` | A secret wasn't generated. Run the `sed` line in step 4. |
| vLLM exits with `CUDA driver version is insufficient` | The driver is older than 580. Set `VLLM_TAG=v0.32.0-cu129` in `.env`, then `docker compose --profile gpu up -d`. |
| vLLM `unhealthy` after 20 minutes | Read `docker compose logs vllm`. A download stuck on rate limits gets faster with an `HF_TOKEN`. `CUDA out of memory` means another process is using the GPU: check `nvidia-smi`. |
| `/health` returns 503, `"database": "unreachable"` | Read `docker compose logs db`. |
| `password authentication failed` after changing `POSTGRES_PASSWORD` | Postgres reads that setting only when it first creates the database. Set the new password inside it, as shown below, then restart. |
| `/ask` fails while `/health` is ok | vLLM is still loading. Wait for `docker compose ps` to show it `healthy`. |
| The page asks you to log in again straight after you log in | The browser didn't keep the `Secure` cookie: you're on `http://` to a name other than `localhost`. Use the SSH tunnel (step 7) until HTTPS (#92). |
| `Matter not found` | The user isn't a member of that matter, or it doesn't exist (the answer is the same, on purpose). Add them with `python -m app.admin add-member EMAIL MATTER_ID`. |
| `Too many failed logins` | Wait the minutes it says. An admin can set a new password with `python -m app.admin reset-password`. |
| `port is already allocated` | Something else uses port 8080. `scripts/preflight.sh` shows it. |

To set a new database password inside Postgres:

```bash
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "ALTER USER CURRENT_USER PASSWORD '\''$1'\''"' _ "<new password>"
```

To see everything at once: `docker compose ps`, `docker compose logs --tail 100`, `nvidia-smi`. When you ask for help, `scripts/preflight.sh` output is safe to share: it never prints secrets.
