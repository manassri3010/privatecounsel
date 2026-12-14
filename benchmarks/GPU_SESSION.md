# GPU session checklist (E2E Networks)

A step-by-step plan for one rented-GPU session. The meter runs from **Launch** until **Delete**, so everything that can be done on the Mac is done before launching.

One **A100 80 GB** session produces two sets of results:
- **Phase 1:** speed benchmarks (TTFT, ITL, throughput, cost per million tokens) for Qwen3-8B in BF16, FP8 and AWQ.
- **Phase 3 baseline (#47):** the 50 eval questions and 8 prompt-injection attacks, answered by each of the three models. The evals run on the Mac, which has the database and corpus, and reach vLLM on the node through an SSH tunnel. vLLM is never on a public port.

A budget comparison on an **L4** (what a small firm could afford) can be a later session: run sections B–H with `L4` as the GPU name, benchmarks only.

## A100 and FP8

The A100 (Ampere) has no FP8 hardware. vLLM still runs the FP8 model: it stores the weights in 8 bits and computes in 16 bits (the "Marlin" weight-only kernel). So on the A100, FP8 saves memory but shouldn't be expected to beat BF16 on speed the way it would on an L40S or H100. Step F checks which kernel vLLM used, and the report must say so next to the FP8 numbers.

## Time and cost

A100 80 GB on-demand: **₹189 per GPU-hour excluding 18% GST (₹223.02 including)**, checked 14 Dec 2026. E2E's docs don't say how billing is rounded, so plan as if every started hour is charged in full.

| Step | Time | Cost at ₹189/h |
| --- | --- | --- |
| A. Prepare on the Mac | 15 min | free |
| B. Launch the node | 5–10 min | ₹16–32 |
| C. Check the machine | 5 min | ₹16 |
| D. Copy the code over | 2 min | ₹6 |
| E. Smoke test (AWQ, tiny run) | 10 min | ₹32 |
| F. Benchmarks, 3 models | 35–40 min | ₹110–126 |
| G. Evals, 3 models | 25–30 min | ₹79–95 |
| H. Copy results to the Mac | 3 min | ₹9 |
| I. **Delete the node** | 2 min | ₹6 |
| **Session total** | **about 1.5–2 h** | **₹284–342; plan for 2 full hours: ₹378 (₹446 with GST)** |

That leaves most of the ₹2,000 credit for a re-run or the L4 session.

---

## A. Prepare on the Mac (before launching; free)

- [ ] `main` is up to date and CI is green: `git switch main && git pull && gh run list -L1`
- [ ] Docker Desktop is running (not paused) and the database is up: `docker compose up -d db`
- [ ] The eval corpus is exactly as the questions expect (21 documents, 583 chunks):
  ```bash
  docker compose exec db sh -c 'psql -U $POSTGRES_USER -d $POSTGRES_DB -c "select count(distinct document_id), count(*) from chunks where matter_id = '\''public-corpus'\''"'
  ```
- [ ] The evals work locally and the embedding model is downloaded (seconds): `.venv/bin/python -m evals.run --retrieval-only --out /tmp/evalcheck`, which should show retrieval@5 93%.
- [ ] The Mac won't sleep during the session: keep it plugged in, or run `caffeinate -d` in a spare terminal.
- [ ] SSH key exists: `cat ~/.ssh/id_ed25519.pub`. Paste it into E2E MyAccount when creating the node.
- [ ] Optional: a Hugging Face **read-only** token (huggingface.co → Settings → Access Tokens). Qwen3 isn't gated; a token only avoids download rate limits.
- [ ] Note the launch time and set a phone timer for 2 hours.
- [ ] Have this file open.

## B. Launch the node (5–10 min)

- [ ] MyAccount → **Compute → Nodes → Add New Node → GPU** tab, in the region that lists the A100.
- [ ] Pick **A100 80 GB**, single-GPU plan (not 2x/4x/8x).
- [ ] OS: **Ubuntu 22.04**. GPU images on 22.04 come with Docker and the NVIDIA Container Toolkit; 24.04 images don't.
- [ ] Check the plan's **disk is at least 100 GB**: the vLLM image is about 20 GB and the three models about 32 GB.
- [ ] **Billing: On-Demand.** Not Committed: committed plans are charged for the whole term even if the node is deleted early.
- [ ] **SSH Keys:** select your key.
- [ ] Check **Estimated Cost** in the Summary panel (₹189/h), then **Launch**.
- [ ] Wait for **Running**; the public IP is on the same row. The username and password arrive by email.

On the Mac, save the address for the commands below (use the username from the email):

```bash
export NODE=root@<public-ip>
ssh $NODE
```

## C. Check the machine (5 min)

On the node:

```bash
nvidia-smi                       # GPU name, memory, driver version, max CUDA version
df -h /                          # at least 60 GB free
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi -L   # containers see the GPU
which tmux || sudo apt install -y tmux
```

- **Driver below 580** (first line of `nvidia-smi`): use the CUDA 12.9 build of vLLM by running `export VLLM_TAG=v0.32.0-cu129`. Don't install a new driver; that needs a reboot and costs time. `run.sh` checks this too.
- **`permission denied` from docker:** `sudo usermod -aG docker $USER`, then log out and back in.
- **`unknown flag: --gpus`** or **`could not select device driver`:** the NVIDIA Container Toolkit is missing; see E2E's "Run GPU workloads in Docker" guide.

## D. Copy the code over (2 min)

The repo is private, so instead of cloning (which would need a GitHub token on a rented machine), send the committed files from the Mac. `git archive` copies exactly what's in `main`, never `.env` or `.venv`.

On the Mac:

```bash
cd ~/Desktop/main/Projects/privatecounsel
git archive --format=tar main | ssh $NODE 'mkdir -p privatecounsel && tar -x -C privatecounsel'
```

On the node, start a **tmux** session so runs keep going if the SSH connection drops (reconnect with `tmux attach`):

```bash
tmux new -s bench
cd ~/privatecounsel
read -rs HF_TOKEN && export HF_TOKEN    # optional: paste the token (not saved in shell history), press Enter
```

## E. Smoke test (10 min)

A tiny run with the smallest model, to prove the whole pipeline works before spending time on full runs. It also downloads the vLLM image and the AWQ weights, so the real AWQ run starts faster.

```bash
CONCURRENCIES=1 NUM_PROMPTS=4 benchmarks/run.sh smoke Qwen/Qwen3-8B-AWQ
ls benchmarks/results/smoke_*/          # c1.json, metadata.json, nvidia-smi.txt, ...
rm -rf benchmarks/results/smoke_*       # keep it out of the report
```

If this fails, read the last lines it prints and `benchmarks/results/smoke_*/vllm.log`. Fix, re-run. Don't start the full runs until it passes.

## F. Benchmarks (35–40 min)

Use exactly `A100` as the GPU name; `report.py` matches the price by it. Smallest model first, so a problem shows up early and cheaply.

```bash
benchmarks/run.sh A100 Qwen/Qwen3-8B-AWQ
benchmarks/run.sh A100 Qwen/Qwen3-8B-FP8
benchmarks/run.sh A100 Qwen/Qwen3-8B
```

Each run prints the median TTFT, ITL and output throughput per concurrency level as it goes. If a run fails, it says why and removes the container; fix and re-run just that model.

After the FP8 run, record which kernel vLLM used (see "A100 and FP8" above), and note the line for the results PR:

```bash
grep -i -m5 "fp8\|marlin" benchmarks/results/A100_Qwen_Qwen3-8B-FP8_*/vllm.log
```

## G. Evals (25–30 min)

For each model: serve it on the node, answer the questions from the Mac, stop it. The weights are already downloaded from step F, so each model starts in a few minutes.

**1. On the node** (in tmux), serve the first model. It prints `Serving ...` when ready:

```bash
SERVE_ONLY=1 benchmarks/run.sh A100 Qwen/Qwen3-8B-AWQ
```

Serving uses the same settings as `docker-compose.yml`, including Qwen3's thinking turned off (decision 003). vLLM listens on the node's 127.0.0.1 only.

**2. On the Mac, terminal 2:** open the tunnel and leave it open for the whole of step G. Local port 8001 avoids a clash with the API if it's running on 8000.

```bash
ssh -N -L 8001:127.0.0.1:8000 $NODE
```

**3. On the Mac, terminal 3:** check that the tunnel reaches vLLM, then run both evals:

```bash
cd ~/Desktop/main/Projects/privatecounsel
export LLM_BASE_URL=http://localhost:8001/v1 VLLM_API_KEY=bench-local-only
curl -s -H "Authorization: Bearer $VLLM_API_KEY" $LLM_BASE_URL/models | head -c 200; echo   # lists the model

export LLM_MODEL=Qwen/Qwen3-8B-AWQ
.venv/bin/python -m evals.run; .venv/bin/python -m evals.injection
```

The environment variables override `.env`, which stays pointed at Ollama. Results are saved to `evals/results/`.

**4. On the node:** stop the server with **Ctrl-C** and serve the next model. Repeat steps 1 and 3 (the tunnel stays open) for:

```bash
SERVE_ONLY=1 benchmarks/run.sh A100 Qwen/Qwen3-8B-FP8      # then on the Mac: export LLM_MODEL=Qwen/Qwen3-8B-FP8
SERVE_ONLY=1 benchmarks/run.sh A100 Qwen/Qwen3-8B          # then on the Mac: export LLM_MODEL=Qwen/Qwen3-8B
```

If an answer looks like it contains `<think>` text, stop: thinking isn't turned off, and the scores would be wrong.

## H. Copy results to the Mac (3 min)

Eval results are already on the Mac. Copy the benchmark results:

```bash
cd ~/Desktop/main/Projects/privatecounsel
rsync -av --exclude serve/ $NODE:privatecounsel/benchmarks/results/ benchmarks/results/
ls benchmarks/results/ evals/results/
.venv/bin/python benchmarks/report.py --price A100=189 --inr-per-usd <today's rate>
```

Check that there are 3 benchmark folders, the report shows every model, and there are 6 eval files (3 × `evals.run`, 3 × `evals.injection`) **before** deleting the node. After deletion, the node's data is gone.

## I. Delete the node (2 min)

**Powering off does not stop billing. Only deleting does.**

- [ ] MyAccount → **Nodes** → the node's **Actions** → **Delete Node** → confirm. If it says accidental protection is enabled, turn that off in **Actions** first.
- [ ] The node is gone from the list.
- [ ] Nothing else is left billing: saved images, reserved IPs, volumes.
- [ ] Close the tunnel (Ctrl-C in terminal 2) and stop `caffeinate`.
- [ ] Later that day: **Billing** in MyAccount shows the session cost and no ongoing charge.

## After the session (on the Mac, free)

- [ ] Branch, commit the benchmark folders and the eval results (`vllm.log` stays local; it's gitignored), open a PR: `git switch -c results/a100-<date>`
- [ ] Save the report as `benchmarks/results.md`, with the FP8 kernel note, and update the Results table in `README.md`.
- [ ] Compare the eval results with the targets (decision 007); this closes #47 and decides what #49 tunes.
- [ ] Note anything that went wrong or took longer than planned in this file, so the next session is faster.
