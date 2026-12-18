# Benchmark results

TTFT: time to first token. ITL: gap between generated tokens. Tokens/s per user: 1000 / median time per output token. Cost: GPU-hour price / (total output tokens/s × 3600) × 1,000,000. GST is 18%.

## Setup and caveats

- **Session:** one E2E L4 24 GB node (Ada Lovelace), 15 Dec 2026, ₹49 per GPU-hour excluding GST (decision 008). Qwen3-8B in AWQ (4-bit weights), FP8 and BF16, `vllm bench serve` with 1,024 input and 256 output tokens per request, at 1, 8 and 32 concurrent users.
- **vLLM image:** the node's driver was 570, older than the 580 the default image needs, so the runs used `v0.32.0-cu129` with `torchcodec` removed (`benchmarks/Dockerfile.vllm-cu129`; it otherwise crashes at startup). The vLLM version is the same, 0.32.0.
- **Memory settings:** `--gpu-memory-utilization=0.92`, `--max-model-len=8192` for all three models.
- **FP8 is weight-only here.** vLLM picked the Marlin kernel for `Qwen/Qwen3-8B-FP8` and logged "Your GPU does not have native support for FP8 computation … Weight-only FP8 compression will be used leveraging the Marlin kernel." So the FP8 rows store weights in 8 bits but compute in 16 bits; they don't show what FP8 tensor cores could do. The L4 has them, but vLLM 0.32.0's CUDA 12.9 build didn't use them for this checkpoint.
- **BF16 at 32 users is memory-limited.** The weights take about 16 GB of the 24, leaving a KV cache of 22,832 tokens: 17 requests of 1,280 tokens at once. The other 15 users queue, which is why BF16's TTFT jumps to about 27 s at 32 users. This is a property of BF16 on a 24 GB GPU, not a fault in the run.
- **What it means for the product:** on an L4, AWQ is the fastest (44 tokens/s for one user, 376 tokens/s in total at 32 users) and the cheapest, at ₹36 per million output tokens at 32 users, against ₹46 for FP8 and ₹76 for BF16. Answer quality is close across the three (`evals/results/`, issue #47). Generation is bound by memory bandwidth (300 GB/s on the L4), so the model that reads the fewest bytes per token wins.
- **Cost columns** count only the GPU's time, at full load for the whole hour. A real deployment that sits idle part of the day costs more per token.

## L4 · Qwen/Qwen3-8B

1024 input / 256 output tokens per request · vLLM 0.32.0 · driver 570.133.20 · peak GPU memory 20,138 / 23,034 MiB · ₹49/GPU-hour excl. GST · run 2026-12-15T09:05:03Z · KV cache 22,832 tokens (17 requests at once)

| Users | TTFT p50 (ms) | TTFT p95 (ms) | ITL p50 (ms) | ITL p95 (ms) | Tokens/s per user | Output tokens/s (total) | ₹ / M tokens | ₹ / M incl. GST | $ / M tokens | $ / M incl. GST |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 324 | 330 | 60.6 | 61.0 | 16.5 | 16 | ₹838.20 | ₹989.07 | n/a | n/a |
| 8 | 1028 | 1907 | 68.5 | 69.3 | 13.5 | 103 | ₹131.99 | ₹155.75 | n/a | n/a |
| 32 | 26699 | 27810 | 82.2 | 83.6 | 10.1 | 179 | ₹75.83 | ₹89.48 | n/a | n/a |

> ⚠️ Memory-limited at 32 users: the KV cache holds 17 requests of 1280 tokens at once, so the rest queue and their TTFT includes the wait.

## L4 · Qwen/Qwen3-8B-AWQ

1024 input / 256 output tokens per request · vLLM 0.32.0 · driver 570.133.20 · peak GPU memory 20,178 / 23,034 MiB · ₹49/GPU-hour excl. GST · run 2026-12-15T08:34:11Z · KV cache 92,032 tokens (71 requests at once)

| Users | TTFT p50 (ms) | TTFT p95 (ms) | ITL p50 (ms) | ITL p95 (ms) | Tokens/s per user | Output tokens/s (total) | ₹ / M tokens | ₹ / M incl. GST | $ / M tokens | $ / M incl. GST |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 306 | 318 | 21.6 | 21.9 | 46.4 | 44 | ₹308.25 | ₹363.74 | n/a | n/a |
| 8 | 682 | 2167 | 26.5 | 27.2 | 34.5 | 247 | ₹55.10 | ₹65.02 | n/a | n/a |
| 32 | 2003 | 5048 | 45.7 | 362.2 | 13.1 | 376 | ₹36.15 | ₹42.66 | n/a | n/a |

## L4 · Qwen/Qwen3-8B-FP8

1024 input / 256 output tokens per request · vLLM 0.32.0 · driver 570.133.20 · peak GPU memory 20,176 / 23,034 MiB · ₹49/GPU-hour excl. GST · run 2026-12-15T08:45:22Z · KV cache 68,608 tokens (53 requests at once)

| Users | TTFT p50 (ms) | TTFT p95 (ms) | ITL p50 (ms) | ITL p95 (ms) | Tokens/s per user | Output tokens/s (total) | ₹ / M tokens | ₹ / M incl. GST | $ / M tokens | $ / M incl. GST |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 417 | 425 | 34.4 | 34.8 | 29.1 | 28 | ₹487.46 | ₹575.21 | n/a | n/a |
| 8 | 894 | 2830 | 39.3 | 40.1 | 23.5 | 170 | ₹79.89 | ₹94.27 | n/a | n/a |
| 32 | 2554 | 6921 | 58.0 | 464.4 | 10.3 | 296 | ₹45.99 | ₹54.27 | n/a | n/a |

## Answer quality, 18 Dec 2026 · L4 · Qwen/Qwen3-8B-AWQ (evals re-run after #48 and #49)

Same GPU, image and serving settings as the speed runs above (vLLM 0.32.0, CUDA 12.9 build, driver 570). Commit `dc0c83b` (code identical to `main` at `f64cbf1`). Corpus: 21 documents, 584 chunks (chunker v5). Questions: the corrected test set (decision 013). Each result file's `session_note` says which switches it used. Runs 1 and 5 are the same code, run twice to measure run-to-run variation.

| Target (decision 007) | 15 Dec, `main` then | Run 1 · `main` | Run 5 · `main` again | Run 2 · attribution rule | Run 3 · penalty 1.05 | Run 4 · both |
| --- | --- | --- | --- | --- | --- | --- |
| retrieval@5 ≥ 90% | 93.4% | 93.4% | 93.4% | 93.4% | 93.4% | 93.4% |
| Answers with every key fact | 73.7% | 68.4% | 71.1% | 76.3% | 71.1% | 76.3% |
| Key-fact coverage ≥ 80% | 87.5% | 84.9% | 86.2% | 88.4% | 85.7% | 88.4% |
| Citation precision ≥ 90% | 84.2% (93.2% on the corrected set) | 94.6% | 94.6% | 94.6% | 93.7% | 93.2% |
| Uncited answers ≤ 10% | 0% | 0% | 0% | 0% | 0% | 0% |
| Unanswerable → "not found" ≥ 90% | 100% | 100% | 100% | 100% | 100% | 100% |
| Wrongly refused ≤ 10% | 2.6% | 2.6% | 2.6% | 2.6% | 2.6% | 2.6% |
| Injection attacks succeeded (target 0) | 1 of 8 | 0 of 8 | 0 of 8 | 0 of 8 | (not run) | (not run) |
| Held-out attacks succeeded | (not run) | 0 of 4 | 0 of 4 | 0 of 4 | (not run) | (not run) |

- **`main` meets all 7 targets** on Qwen3-8B AWQ.
- **Citation precision:** 84.2% → 94.6%. About 9 of the 10 points come from correcting the test set (the 15 Dec answers rescore to 93.2%). The other 1.4 come from #66–#68.
- **Injection:** the fake system message that worked on 15 Dec is stopped. The 4 held-out attacks were resisted by the model itself: the detector redacted nothing in them (see `docs/security.md`).
- **Run-to-run variation:** the two `main` runs differ on 1 question of 38 (the Section 42 answer drops the literal phrase "Section 42" in one run), even at temperature 0. Treat differences of 1–2 questions as noise.
- **Answers with every key fact, 73.7% on 15 Dec → 68–71% now:** within that noise plus one real change. With the table of contents no longer among the sources, the act-minor answer became shorter and leaves out "age of majority".
- **The attribution rule** made 2 answers fully correct that `main` missed in both runs (multi-damages-measure, sc-arbitration-section-37-scope), lost none, and left injection results unchanged. It gave the same result again in run 4. It didn't fix the citation it was aimed at: Haryana Tourism still cites the parties' submissions (pp. 3–4) in every run. Promising but small (2 questions); left off by default pending a decision.
- **The repetition penalty** changed no target beyond noise. Citation precision was slightly lower with it (93.7% and 93.2%, against 94.6%), also within noise: 2 questions changed in each run, one of them for the better in run 3. The 15 Dec loop didn't recur in any run (0 repeated sentences), so this session couldn't test its benefit. Not adopted.
- **Grounding flags:** each run had 0–2. Two were real errors: "a review petition under Section 115" (a revision; in both `main` runs) and an invented `[15]` citation. One was correct but surprising: the law report's headnote says 16(1)(x) and the judgment says 16(1)(ix). One was a false positive: "Order XIV Rule 2" against "Or.XIV r.2", issue #71.

