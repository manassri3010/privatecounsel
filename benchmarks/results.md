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
