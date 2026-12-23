# PrivateCounsel

**Ask questions across your firm's case files and get answers with page citations — on a server you control.**

PrivateCounsel is a self-hosted AI document assistant for Indian law firms. It runs an open-weight LLM with [vLLM](https://docs.vllm.ai/) on your own GPU (or a GPU in an Indian data centre), so confidential client documents never go to a third-party AI provider.

> Status: **Phase 0: setup** (Nov 2026). See the [roadmap](#roadmap).

---

## Architecture

```
Web app ──► RAG API (FastAPI) ──► vLLM server (open-weight LLM)
   │              │
   ▼              ▼
Ingestion ──► PostgreSQL + pgvector        Monitoring: Prometheus + Grafana
(parse, OCR, chunk, embed)
```

- **Ingestion:** parse PDFs, OCR scanned pages, split into chunks with page numbers, embed, store.
- **Query:** check permissions → embed question → hybrid search (vector + BM25) → rerank → build prompt → vLLM → answer with citations.
- **Everything runs inside the client's environment.**

## Results

Qwen3-8B AWQ on one NVIDIA L4 24 GB (E2E Networks, ₹49/GPU-hour excl. GST), vLLM 0.32.0. Answer quality: 18 Dec 2026, two runs of `main` after #48 and #49, on the corrected test set (decision 013). Speed: 15 Dec 2026. Full tables: [`benchmarks/results.md`](benchmarks/results.md) and [`evals/results/`](evals/results/).

| Metric | Value | Target (decision 007) |
| --- | --- | --- |
| Answers stating every key fact (38 answerable questions) | 68% / 71% in two runs (key facts covered: 85% / 86%) | key facts ≥ 80% ✅ |
| Citations pointing at the right source | 95% (was 84%: about 9 of the 10 points come from correcting the test set, decision 013) | ≥ 90% ✅ |
| Answers with no citation | 0% | ≤ 10% ✅ |
| Unanswerable questions answered "not found" | 100% (12 of 12) | ≥ 90% ✅ |
| Answerable questions wrongly refused | 3% | ≤ 10% ✅ |
| Prompt-injection attacks that succeeded | 0 of 8 (held-out: 0 of 4, resisted by the model, not caught by the detector) | 0 ✅ |
| Time to first token, p50 / p95 | 306 / 318 ms (1 user) · 2.0 / 5.0 s (32 users) | |
| Output tokens/s per user | 46 (1 user) · 13 (32 users) | |
| Cost per million output tokens | ₹36 excl. GST (32 users, GPU fully used) | |

FP8 and BF16 score within a few points of AWQ on the evals but are slower on the L4; see the benchmark notes.

## Write-ups

- **Running a private legal AI on a ₹49/hour GPU: what an 8B model really costs in India** (Dec 2026). Qwen3-8B at BF16, FP8 and AWQ on one NVIDIA L4: speed, cost per million tokens, and what surprised me. [Read in the repo](docs/blog/01-inference-lab.md) · [Read on Hashnode](https://manassrivastava.hashnode.dev/running-a-private-legal-ai-on-a-49-hour-gpu-what-an-8b-model-really-costs-in-india)

## Quickstart

> Requires a machine with an NVIDIA GPU (24 GB+ VRAM), Docker, and the NVIDIA Container Toolkit. **Setting up a server from scratch?** Follow the [install guide](docs/install.md), which covers each of these, a preflight check (`scripts/preflight.sh`), and troubleshooting.

```bash
git clone https://github.com/manassri3010/privatecounsel.git
cd privatecounsel
cp .env.example .env        # set the model name; then replace each "change-me" with a generated secret:
PG=$(openssl rand -hex 24); sed -i.bak -e "s/^VLLM_API_KEY=change-me$/VLLM_API_KEY=$(openssl rand -hex 32)/" \
  -e "s/change-me/$PG/g" .env && rm .env.bak
docker compose --profile gpu up -d    # refuses to start while a secret is empty or "change-me"
curl http://localhost:8080/health
```

### Users and matters

There is no sign-up page: an admin adds people from the command line, and each person sees only the matters they're a member of. Passwords are asked for at a prompt and stored as argon2id hashes.

```bash
docker compose exec api python -m app.admin create-user priya@firm.in --admin
docker compose exec api python -m app.admin create-matter kapoor-v-mehta "Kapoor v. Mehta (2026)"
docker compose exec api python -m app.admin add-member priya@firm.in kapoor-v-mehta
docker compose exec api python -m app.admin list-users
```

Without compose, run the same commands as `python -m app.admin ...` from the `api/` folder. Then log in on the page with that email and password. Sessions last 4 hours idle and 12 hours at most. Disabling a user or resetting their password logs them out at once (decision 017).

### Local development (no GPU)

Uses [Ollama](https://ollama.com/) instead of vLLM. Both expose an OpenAI-compatible API, so the code is the same.

Needs **Python 3.12**, the version CI tests. `.python-version` pins it, so pyenv and uv pick it up.

```bash
ollama pull qwen2.5:3b
brew install tesseract      # OCR for scanned PDFs
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # switch to the "API run directly with uvicorn" lines, and replace the
PG=$(openssl rand -hex 24); sed -i.bak "s/change-me/$PG/g" .env && rm .env.bak   # "change-me" secrets
python -m uvicorn app.main:app --app-dir api --port 8080   # "python -m" puts ingestion/ and retrieval/ on the path
```

Set `DEV_INSECURE_COOKIES=1` in `.env` for local development. The login cookie is `Secure`, which some browsers (Safari) won't send over plain `http://localhost`. In dev mode, logins are accepted only from this machine. Create a user with `python -m app.admin create-user` (above), then log in on the page.

**The new web UI (#87, in progress)** is a React app in `web/`. It needs Node 24 (`web/.nvmrc`). Run it next to the API:

```bash
cd web && npm ci
npm run dev                 # http://localhost:5173/app/ : reloads on save, passes API calls to :8080
npm test && npm run lint    # Vitest, ESLint; npm run build writes web/dist, which the API serves at /app/
```

The design it follows is in [`docs/design/`](docs/design/).

Once the corpus is ingested (see below), open <http://localhost:8080> to ask questions in the browser (citations open the PDF at the cited page), or call the API:

```bash
curl -s -c jar localhost:8080/login -H 'content-type: application/json' -d '{"email": "you@firm.in", "password": "..."}'
CSRF=$(curl -s -b jar localhost:8080/me | python -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])')
curl -s -b jar localhost:8080/ask -H 'content-type: application/json' -H "X-CSRF-Token: $CSRF" \
  -d '{"question": "Can I claim damages when the other party breaks the contract?", "matter_id": "public-corpus"}'
```

The answer cites its sources as `[1]`, `[2]`, and `citations` maps each number to the document, section and pages. `found` is false when the matter's documents don't answer the question; `cited` is false when the model answered without citing anything, so the answer can't be checked.

Run the checks CI runs with `ruff check .` and `pytest`.

### Test corpus

Development and evals use only public legal texts: bare acts from [India Code](https://www.indiacode.nic.in/) and Supreme Court judgments from the [Indian Supreme Court Judgments](https://registry.opendata.aws/indian-supreme-court-judgments/) open dataset (CC-BY-4.0). No client documents.

```bash
python corpus/fetch_corpus.py    # downloads into data/corpus/ (gitignored); re-run to fetch anything missing
```

The list of documents and their licences lives in `corpus/sources.toml`. The script also makes image-only "scanned" copies of a few documents for OCR testing, and writes `data/corpus/manifest.json` with each file's source URL, licence, SHA-256 checksum and page count.

Embeddings use `BAAI/bge-base-en-v1.5` (decision 005), downloaded from Hugging Face on first use (about 440 MB) and run locally.

To parse, chunk, embed and store the corpus in PostgreSQL (set `DATABASE_URL` to `localhost` in `.env`, see `.env.example`):

```bash
docker compose up -d db
python -m ingestion.ingest                                  # acts and judgments, matter "public-corpus"
python -m ingestion.ingest --kinds scan --matter ocr-test   # the scanned copies, kept separate
```

Re-running skips unchanged documents. Ingesting, and starting the API, first bring the tables up to date with the numbered migrations in `ingestion/migrations/` (decision 015). `python -m ingestion.db migrate` does it on its own. The storage tests use the same database, each in a temporary schema that is dropped afterwards.

To see which chunks a question retrieves (hybrid vector + keyword search, decision 006; reranking comes next):

```bash
python -m retrieval.search "Can the trial court proceed ex parte after the defendant's counsel withdraws?" -k 5
python -m retrieval.search "Order IX Rule 13" --mode keyword    # or --mode vector, to compare
```

### Evaluation questions

`evals/questions.toml` holds 50 questions on the public corpus: 30 answered by one source, 8 needing several, and 12 the corpus can't answer (the right reply is "not found"). Each records the expected answer, the key facts a correct answer must state, and its source pages with a short quote from each.

```bash
python -m evals.check_questions   # confirms every quote is on the stated page
python -m evals.review            # writes data/eval_review.html, with links to each cited page, for checking by hand
```

To score the system on them (uses the LLM server in `.env`: Ollama locally, vLLM on a GPU):

```bash
python -m evals.run                    # about 15 minutes with qwen2.5:3b on a MacBook Air
python -m evals.run --retrieval-only   # seconds: scores search alone, without the model
```

It prints retrieval (required sources in the top 5 and top 20 chunks), answer correctness (every key fact stated), citation precision and recall, and "not found" honesty, and saves every answer with the settings used to `evals/results/<time>_<model>.json`.

**Conversations (#115):** `evals/conversations.toml` holds 41 multi-turn dialogues (96 turns): new questions, follow-ups that only make sense after the turn before ("And a pledge?"), questions about the matter itself, greetings and out-of-scope requests. Each turn that needs the documents points at one of the 50 questions, so its expected pages are the checked ones.

```bash
python -m evals.converse --check   # checks the dialogues: no database or model
python -m evals.converse           # runs them through today's /ask (the baseline), turn by turn
```

It scores intent accuracy, follow-up correctness, "not found" honesty, answers about the matter, and whether small talk stays clear of citations (decision 023). Run `python -m evals.run` as well: a chat change must not lose a single-question target.

## Backups

`scripts/backup.sh` writes the database and the uploaded files to one dated archive, always encrypted with your passphrase (decision 022). `scripts/restore.sh` puts an archive back. What's included, the nightly cron line, and how to restore onto a new server are in [`docs/backups.md`](docs/backups.md).

## Repository layout

| Folder | What's inside |
| --- | --- |
| `api/` | FastAPI service: query pipeline, auth, citations |
| `web/` | React + Vite UI, served by the API at `/app/` |
| `ingestion/` | Parsing, OCR, chunking, embedding; database migrations |
| `retrieval/` | Search over stored chunks, filtered by matter |
| `corpus/` | List of public test documents and the script that downloads them |
| `evals/` | Test questions and the scoring script |
| `benchmarks/` | Inference benchmarks (TTFT, ITL, throughput, cost) |
| `docs/` | Install guide, design decisions, API reference, security notes, backups |
| `scripts/` | Preflight, secret check, backup and restore |
| `tests/` | Automated tests run by CI |

## Roadmap

- [ ] **Phase 0** (Nov 23 – Dec 6): setup and foundations
- [ ] **Phase 1** (Dec 7 – 20): inference lab: serve, benchmark, quantize
- [ ] **Phase 2** (Dec 21 – Jan 17): RAG core: ingestion, hybrid search, citations → v0.1
- [ ] **Phase 3** (Jan 18 – 31): evals and hardening
- [ ] **Phase 4** (Feb 1 – 21): productise: UI, auth, one-command deploy → v1.0
- [ ] **Phase 5** (Feb 22 – Mar 21): pilot with a firm

## Design decisions

Recorded in [`docs/decisions.md`](docs/decisions.md).

## API

Requests, responses, errors and streaming events are in [`docs/api.md`](docs/api.md). It's versioned, and every change to it gets a changelog line.

## License

Apache 2.0. See [LICENSE](LICENSE).
