# GPU session checklist (E2E Networks)

A step-by-step plan for one rented-GPU session. The meter runs from **Launch** until **Delete**, so everything that can be done on the Mac is done before launching.

One **L4 24 GB** session produces two sets of results:
- **Phase 1:** speed benchmarks (TTFT, ITL, throughput, cost per million tokens) for Qwen3-8B in BF16, FP8 and AWQ.
- **Phase 3 baseline (#47):** the 50 eval questions and 8 prompt-injection attacks, answered by each of the three models. The evals run on the Mac, which has the database and corpus, and reach vLLM on the node through an SSH tunnel. vLLM is never on a public port.

The L4 is also what a small firm could afford to run the product on, so these are the numbers a client would see. A comparison on a bigger GPU (L40S or A100) can be a later session: run sections B–H with that GPU's name.

## Re-run after #48 and #49: evals only, AWQ (about 1.5 h, ₹98 for 2 full hours, ₹116 with GST)

Serving hasn't changed since 15 Dec, so the speed benchmarks (step F) are skipped. This session answers the eval
questions and the injection attacks with **Qwen/Qwen3-8B-AWQ** on `main`, then tries the two #49 candidates.
Follow the full checklist below for steps A–E, G (AWQ only), H and I, with these changes:

- **A:** the corpus check must show **21 documents, 584 chunks**. If it shows 583, run `.venv/bin/python -m ingestion.ingest` first.
- **E:** run the smoke test as written: it also downloads the image and the AWQ weights.
- **F:** skip.
- **G:** serve AWQ once (`SERVE_ONLY=1 benchmarks/run.sh L4 Qwen/Qwen3-8B-AWQ`), keep it running, and on the Mac run these in order. Each line is one eval run of about 10–15 minutes:

  ```bash
  export LLM_MODEL=Qwen/Qwen3-8B-AWQ
  # 1. main as it is: the numbers for the README, #48 and #49
  .venv/bin/python -m evals.run && .venv/bin/python -m evals.injection
  # 2. attribution rule (a party's submission must not be reported as the court's holding)
  .venv/bin/python -m evals.run --attribution-rule && .venv/bin/python -m evals.injection --attribution-rule
  # 3. a mild repetition penalty (against the answer that looped)
  .venv/bin/python -m evals.run --repetition-penalty 1.05
  ```

  Then, only if 2 and 3 each helped without hurting another target, run both together:
  `.venv/bin/python -m evals.run --attribution-rule --repetition-penalty 1.05`.
  The variant is in each result file's name and `settings.variant`.
- **H:** there are no benchmark folders to copy. Check that `evals/results/` has the new files: 4 or 5 runs and 2 injection runs.
- **I:** delete the node as soon as the evals are done.

**Why 1.05:** the penalty lowers the chance of any token already in the prompt or the answer, and the sources are in the prompt. A strong one would push the model away from quoting the provision word for word, which rule 5 asks for. 1.05 is about the mildest setting that changes anything, so if it fixes the loop, it does so with the least side effect.

## L4: FP8 and memory

**FP8 is not native in practice.** The L4 is an Ada Lovelace GPU with FP8 tensor cores, but on 15 Dec vLLM 0.32.0 (CUDA 12.9 build) chose the weight-only Marlin kernel for `Qwen/Qwen3-8B-FP8` anyway: 8-bit weights, 16-bit maths. FP8 was then slower than AWQ, and faster than BF16 only because it reads fewer bytes per token. Step F checks the vLLM log, so a newer vLLM or driver that does use FP8 maths will show up there.

**24 GB is tight for BF16.** vLLM loads the weights first, then turns the rest of its share of GPU memory into the KV cache: the memory that holds each request's context while it's generated. Approximate numbers for the three models:

| Model | Weights | KV cache left (at 0.92) | Requests of 1,280 tokens that fit at once |
| --- | --- | --- | --- |
| AWQ (4-bit) | ~6 GB | ~13 GiB | ~70 |
| FP8 | ~9.5 GB | ~10 GiB | ~55 |
| BF16 | ~16.4 GB | ~4 GiB | ~20–25 |

So at 32 users, BF16 can't hold every request at once: the rest wait in vLLM's queue, and their TTFT includes the wait. That's a real result (BF16 doesn't suit a 24 GB GPU at that load), not a fault. `run.sh` reads the actual KV cache size from the vLLM log, and `report.py` marks any concurrency level that doesn't fit as **memory-limited**.

**Settings, the same for all three models so the comparison is fair:**
- `GPU_MEMORY_UTILIZATION=0.92`: vLLM may use 92% of the GPU's memory. The default 0.90 is fine for AWQ and FP8, but on 24 GB each extra 1% is about 1,600 more tokens of BF16 KV cache. Not higher: vLLM's memory estimate doesn't cover everything (the CUDA context, CUDA graphs), and 0.95 risks running out of memory at startup.
- `MAX_MODEL_LEN=8192`, as in `docker-compose.yml`: the longest single request. vLLM only needs room for one request this long (about 1.1 GiB in BF16) to start. Lowering it wouldn't add KV cache, because the cache is whatever memory is left, however it's split between requests.

## Time and cost

L4 24 GB on-demand: **₹49 per GPU-hour excluding 18% GST (₹57.82 including)**, from E2E's pricing page, Dec 2026. E2E's docs don't say how billing is rounded, so plan as if every started hour is charged in full.

The L4 has about a seventh of an A100's memory bandwidth (300 vs 2,039 GB/s), and generating text is bandwidth-bound, so the runs take longer. BF16 at 1 user is the slowest part, at about 15 tokens/s.

| Step | Time | Cost at ₹49/h |
| --- | --- | --- |
| A. Prepare on the Mac | 15 min | free |
| B. Launch the node | 5–10 min | ₹4–8 |
| C. Check the machine | 5 min | ₹4 |
| D. Copy the code over | 2 min | ₹2 |
| E. Smoke test (AWQ, tiny run) | 10 min | ₹8 |
| F. Benchmarks, 3 models | 45–60 min | ₹37–49 |
| G. Evals, 3 models | 35–45 min | ₹29–37 |
| H. Copy results to the Mac | 3 min | ₹2 |
| I. **Delete the node** | 2 min | ₹2 |
| **Session total** | **about 2–2.5 h** | **₹88–114; plan for 3 full hours: ₹147 (₹173 with GST)** |

That's under a tenth of the ₹2,000 credit, which leaves room for a re-run and a bigger-GPU session later.

---

## A. Prepare on the Mac (before launching; free)

- [ ] `main` is up to date and CI is green: `git switch main && git pull && gh run list -L1`
- [ ] Docker Desktop is running (not paused) and the database is up: `docker compose up -d db`
- [ ] The eval corpus is exactly as the questions expect (21 documents, 584 chunks, 13 of them the Contract Act's table of contents):
  ```bash
  docker compose exec db sh -c 'psql -U $POSTGRES_USER -d $POSTGRES_DB -c "select count(distinct document_id), count(*) from chunks where matter_id = '\''public-corpus'\''"'
  ```
- [ ] The evals work locally and the embedding model is downloaded (seconds): `.venv/bin/python -m evals.run --retrieval-only --out /tmp/evalcheck`, which should show retrieval@5 93%.
- [ ] The Mac won't sleep during the session: keep it plugged in, or run `caffeinate -d` in a spare terminal.
- [ ] SSH key exists: `cat ~/.ssh/id_ed25519.pub`. Paste it into E2E MyAccount when creating the node.
- [ ] Optional: a Hugging Face **read-only** token (huggingface.co → Settings → Access Tokens). Qwen3 isn't gated; a token only avoids download rate limits.
- [ ] Note the launch time and set a phone timer for 3 hours.
- [ ] Have this file open.

## B. Launch the node (5–10 min)

- [ ] MyAccount → **Compute → Nodes → Add New Node → GPU** tab, in the region that lists the L4.
- [ ] Pick **L4 24 GB**, single-GPU plan (not 2x/4x).
- [ ] OS: **Ubuntu 22.04** if offered. GPU images on 22.04 come with Docker and the NVIDIA Container Toolkit; 24.04 images don't (step C installs them in about 3 minutes).
  - Seen 18 Dec 2026 (Delhi-NCR, Ubuntu 22.04.5): Docker 28.2.2 and NVIDIA Container Toolkit 1.18.0 were preinstalled, but the driver was still **570** (CUDA 12.8). So the CUDA 12.9 image build in step C is needed even on this image.
- [ ] Check the plan's **disk is at least 100 GB**: the vLLM image is about 20 GB and the three models about 32 GB.
- [ ] **Billing: On-Demand.** Not Committed: committed plans are charged for the whole term even if the node is deleted early.
- [ ] **SSH Keys:** select your key.
- [ ] Check **Estimated Cost** in the Summary panel (₹49/h), then **Launch**.
- [ ] Wait for **Running**; the public IP is on the same row. The username and password arrive by email.

On the Mac, save the address for the commands below (use the username from the email):

```bash
export NODE=root@<public-ip>
ssh $NODE
```

## C. Check the machine (5 min)

On the node:

```bash
nvidia-smi                       # GPU name (NVIDIA L4), about 23,000 MiB, driver version
df -h /                          # at least 60 GB free
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi -L   # containers see the GPU
which tmux || sudo apt install -y tmux
```

- **Memory already in use** in `nvidia-smi` (more than a few hundred MiB with nothing running): something else is on the GPU, and BF16 may not fit. Tell E2E support, or stop that process, before benchmarking.
- **`docker: command not found`** (Ubuntu 24.04 images): install Docker from Ubuntu's packages and the NVIDIA Container Toolkit from NVIDIA's repository, then re-run the `docker run --gpus` check:
  ```bash
  curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
  curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
    | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
    > /etc/apt/sources.list.d/nvidia-container-toolkit.list
  apt-get update -qq && apt-get install -y -qq docker.io nvidia-container-toolkit
  nvidia-ctk runtime configure --runtime=docker && systemctl restart docker
  ```
- **Driver below 580** (first line of `nvidia-smi`): the default vLLM image needs CUDA 13. Don't install a new driver; that needs a reboot and costs time. Use the CUDA 12.9 build instead, with one fix: v0.32.0-cu129 ships a `torchcodec` built for CUDA 13, and vLLM crashes at startup with `libnvrtc.so.13: cannot open shared object file`. After step D, build the image without it (a few minutes) and use it for every run:
  ```bash
  docker build -t privatecounsel/vllm-openai:v0.32.0-cu129-notorchcodec -f benchmarks/Dockerfile.vllm-cu129 benchmarks
  export VLLM_IMAGE=privatecounsel/vllm-openai:v0.32.0-cu129-notorchcodec
  ```
  `run.sh` uses an image already on the machine without pulling it, and records its name in `metadata.json`.
- **`permission denied` from docker:** `sudo usermod -aG docker $USER`, then log out and back in.
- **`unknown flag: --gpus`** or **`could not select device driver`:** the NVIDIA Container Toolkit is missing; see E2E's "Run GPU workloads in Docker" guide.

## D. Copy the code over (2 min)

The repo is private, so instead of cloning (which would need a GitHub token on a rented machine), send the committed files from the Mac. `git archive` copies exactly what's in `main`, never `.env` or `.venv`.

On the Mac:

```bash
cd ~/code/privatecounsel
git fetch origin
git archive --format=tar origin/main | ssh $NODE 'mkdir -p privatecounsel && tar -x -C privatecounsel'
```

Archive `origin/main` after a fetch rather than switching branches: it sends exactly what's merged, and leaves whatever branch and uncommitted edits the Mac has untouched (18 Dec).

On the node, start a **tmux** session so runs keep going if the SSH connection drops (reconnect with `tmux attach`), and set the L4 memory settings once for everything that follows in this shell:

```bash
tmux new -s bench
cd ~/privatecounsel
export GPU_MEMORY_UTILIZATION=0.92 MAX_MODEL_LEN=8192   # see "L4: FP8 and memory"
# driver below 580 only: build the image from step C, then
# export VLLM_IMAGE=privatecounsel/vllm-openai:v0.32.0-cu129-notorchcodec
read -rs HF_TOKEN && export HF_TOKEN    # optional: paste the token (not saved in shell history), press Enter
```

If you open a new tmux window or reconnect with a new shell, run the `export` lines again.

## E. Smoke test (10 min)

A tiny run with the smallest model, to prove the whole pipeline works before spending time on full runs. It also downloads the vLLM image and the AWQ weights, so the real AWQ run starts faster.

```bash
CONCURRENCIES=1 NUM_PROMPTS=4 benchmarks/run.sh smoke Qwen/Qwen3-8B-AWQ
ls benchmarks/results/smoke_*/          # c1.json, metadata.json, nvidia-smi.txt, ...
rm -rf benchmarks/results/smoke_*       # keep it out of the report
```

It should print a `KV cache: ... tokens` line after vLLM starts. If this fails, read the last lines it prints and `benchmarks/results/smoke_*/vllm.log`. Fix, re-run. Don't start the full runs until it passes.

## F. Benchmarks (45–60 min)

Use exactly `L4` as the GPU name; `report.py` matches the price by it. Smallest model first, so a problem shows up early and cheaply; BF16 last, because it's the one most likely to need a memory fix.

```bash
benchmarks/run.sh L4 Qwen/Qwen3-8B-AWQ
benchmarks/run.sh L4 Qwen/Qwen3-8B-FP8
benchmarks/run.sh L4 Qwen/Qwen3-8B
```

Each run prints the KV cache size, then the median TTFT, ITL and output throughput per concurrency level as it goes. If a run fails, it says why and removes the container; fix and re-run just that model.

**If BF16 doesn't start** (the error is in the last lines printed, full log in its `vllm.log`):
- `No available memory for the cache blocks`, or `max seq len ... larger than the maximum number of tokens that can be stored in KV cache`: the weights left too little room. Re-run with `GPU_MEMORY_UTILIZATION=0.95 benchmarks/run.sh L4 Qwen/Qwen3-8B`.
- `CUDA out of memory` while capturing CUDA graphs: the opposite, vLLM took too much. Re-run with `GPU_MEMORY_UTILIZATION=0.90`.
- Still failing: `MAX_MODEL_LEN=4096`. The benchmark (1,280 tokens) and the evals (about 2,500 tokens of sources plus the question and answer) both fit.

Whatever setting BF16 ends up with is recorded in its `metadata.json`; note it in the results PR, because it then differs from AWQ and FP8.

After the FP8 run, confirm vLLM used the native FP8 kernels (see "L4: FP8 and memory"), and note the line for the results PR:

```bash
grep -i -m5 "fp8\|marlin" benchmarks/results/L4_Qwen_Qwen3-8B-FP8_*/vllm.log
```

A line mentioning **Marlin** means vLLM fell back to weight-only FP8 (16-bit maths), and the report must say so next to the FP8 numbers.

## G. Evals (35–45 min)

For each model: serve it on the node, answer the questions from the Mac, stop it. The weights are already downloaded from step F, so each model starts in a few minutes. The evals send one question at a time, so even BF16 isn't memory-limited here; it's just the slowest to answer.

**1. On the node** (in tmux, with the `export` from step D), serve the first model. It prints `Serving ...` when ready:

```bash
SERVE_ONLY=1 benchmarks/run.sh L4 Qwen/Qwen3-8B-AWQ
```

Serving uses the same settings as `docker-compose.yml`, including Qwen3's thinking turned off (decision 003). vLLM listens on the node's 127.0.0.1 only. If BF16 needed a different memory setting in step F, use the same one here.

**2. On the Mac, terminal 2:** open the tunnel and leave it open for the whole of step G. Local port 8001 avoids a clash with the API if it's running on 8000.

```bash
ssh -N -L 8001:127.0.0.1:8000 $NODE
```

**3. On the Mac, terminal 3:** check that the tunnel reaches vLLM, then run both evals:

```bash
cd ~/code/privatecounsel
export LLM_BASE_URL=http://localhost:8001/v1 VLLM_API_KEY=bench-local-only
curl -s -H "Authorization: Bearer $VLLM_API_KEY" $LLM_BASE_URL/models | head -c 200; echo   # lists the model

export LLM_MODEL=Qwen/Qwen3-8B-AWQ
.venv/bin/python -m evals.run; .venv/bin/python -m evals.injection
```

The environment variables override `.env`, which stays pointed at Ollama. Results are saved to `evals/results/`.

**4. On the node:** stop the server with **Ctrl-C** and serve the next model. Repeat steps 1 and 3 (the tunnel stays open) for:

```bash
SERVE_ONLY=1 benchmarks/run.sh L4 Qwen/Qwen3-8B-FP8      # then on the Mac: export LLM_MODEL=Qwen/Qwen3-8B-FP8
SERVE_ONLY=1 benchmarks/run.sh L4 Qwen/Qwen3-8B          # then on the Mac: export LLM_MODEL=Qwen/Qwen3-8B
```

If an answer looks like it contains `<think>` text, stop: thinking isn't turned off, and the scores would be wrong.

## H. Copy results to the Mac (3 min)

Eval results are already on the Mac. Copy the benchmark results:

```bash
cd ~/code/privatecounsel
rsync -av --exclude serve/ $NODE:privatecounsel/benchmarks/results/ benchmarks/results/
ls benchmarks/results/ evals/results/
.venv/bin/python benchmarks/report.py --price L4=49 --inr-per-usd <today's rate>
```

Check that there are 3 benchmark folders, the report shows every model with its KV cache size, and there are 6 eval files (3 × `evals.run`, 3 × `evals.injection`) **before** deleting the node. After deletion, the node's data is gone.

## I. Delete the node (2 min)

**Powering off does not stop billing. Only deleting does.**

- [ ] MyAccount → **Nodes** → the node's **Actions** → **Delete Node** → confirm. If it says accidental protection is enabled, turn that off in **Actions** first.
- [ ] The node is gone from the list.
- [ ] Nothing else is left billing: saved images, reserved IPs, volumes.
- [ ] Close the tunnel (Ctrl-C in terminal 2) and stop `caffeinate`.
- [ ] Later that day: **Billing** in MyAccount shows the session cost and no ongoing charge.

## After the session (on the Mac, free)

- [ ] Branch, commit the benchmark folders and the eval results (`vllm.log` stays local; it's gitignored), open a PR: `git switch -c results/l4-<date>`
- [ ] Save the report as `benchmarks/results.md` with the FP8 kernel line, and a note that BF16 is memory-limited at 32 users on 24 GB (the report marks the rows). Update the Results table in `README.md`.
- [ ] Compare the eval results with the targets (decision 007); this closes #47 and decides what #49 tunes.
- [ ] Note anything that went wrong or took longer than planned in this file, so the next session is faster.

## Session log

| Date | Node | Ran | Time | Cost |
| --- | --- | --- | --- | --- |
| 18 Dec 2026 | E2E L4 24 GB, Delhi-NCR, Ubuntu 22.04.5, driver 570 | Evals only, Qwen3-8B AWQ: 5 eval runs, 3 injection runs (`benchmarks/results.md`) | 14:18–15:30 IST (72 min) | ₹52.43 taken from credits by deletion (₹1,903.47 → ₹1,851.04); a final charge may still post. 72 minutes at ₹49/h would be ₹58.80 excl. GST. |

Notes from 18 Dec:
- **Each eval run took about 3 minutes** and each injection run about 2, much faster than the 12–15 minutes per model planned. So a full evals-only session fits in about 75 minutes, setup included.
- **`run.sh` writes `vllm.log` only when the server stops.** Copy `serve/` **after** stopping vLLM, or copy it again.

