# Design decisions

One entry per decision: what, why, and what was rejected. Recruiters and clients read this.

## 001: Serve models with vLLM
- **Why:** industry-standard open-source engine; PagedAttention, continuous batching, prefix caching; OpenAI-compatible API.
- **Rejected:** Ollama for production (built for one user, not many concurrent users). Ollama is still used for local development.

## 002: PostgreSQL + pgvector for retrieval
- **Why:** one database for chunks, vectors, users and permissions; simpler to run and back up at a client site.
- **Rejected:** a separate vector database (extra service to operate for small firms).

## 003: Qwen3-8B as the default model
Checked on Hugging Face, 18 Nov 2026.

| | Qwen3-8B | Qwen3.5-9B | Llama 3.1 8B Instruct | Qwen2.5-7B-Instruct |
| --- | --- | --- | --- | --- |
| Released | Apr 2025 | Feb 2026 | Jul 2024 | Sep 2024 |
| Licence | Apache 2.0 | Apache 2.0 | Llama 3.1 Community | Apache 2.0 |
| Gated on Hugging Face | No | No | Yes (manual approval) | No |
| Official FP8 | Yes (Qwen) | No (Red Hat AI) | No (Red Hat AI) | No |
| Official AWQ | Yes (Qwen) | No (community only) | No (community) | Yes (Qwen) |
| Type | Text, dense | Text + vision, hybrid linear attention | Text, dense | Text, dense |
| Native context | 32K | 256K | 128K | 32K |

- **Why:**
  - **Licence:** Apache 2.0 lets us sell setup and hosting with no extra conditions. Llama's licence adds a "Built with Llama" notice, an acceptable-use policy and a 700M-monthly-user threshold.
  - **Easy setup:** the model isn't gated, so no `HF_TOKEN` or approval wait at a client site.
  - **Clean comparison:** Qwen publishes BF16, FP8 and AWQ versions of the same model. Phase 1 compares precisions without mixing in a third party's quantization choices.
  - **Simpler to benchmark:** a plain text-only transformer, supported in vLLM for over a year. The KV-cache and throughput numbers are easy to explain.
  - **Quality:** newer than Llama 3.1 8B and Qwen2.5-7B, and the Qwen3 card reports it beats Qwen2.5-Instruct in non-thinking mode. Our own 50-question eval in Phase 3 makes the final call.
- **Models to benchmark (Phase 1):**
  - BF16: `Qwen/Qwen3-8B`
  - FP8: `Qwen/Qwen3-8B-FP8`
  - AWQ (4-bit): `Qwen/Qwen3-8B-AWQ`
- **Caveats:**
  - **Thinking mode:** Qwen3 "thinks" by default. vLLM turns it off server-wide (`--default-chat-template-kwargs '{"enable_thinking": false}'` in `docker-compose.yml`), because long hidden reasoning is slower and isn't what we want for cited answers. A request can still opt in. This doesn't affect the throughput benchmarks, which use raw prompts.
  - **Context:** 32K native context is enough for RAG (about 5 chunks of 800 tokens plus the answer).
- **Rejected:**
  - **Llama 3.1 8B Instruct:** gated, restrictive licence terms, older, and no official quantizations.
  - **Qwen3.5-9B:** newest and probably the strongest, but it carries a vision encoder we don't need, uses a new hybrid attention design that makes benchmark results harder to compare, and has no official FP8 or AWQ. Re-evaluate in Phase 3 as a quality upgrade.
  - **Qwen2.5-7B-Instruct:** superseded by Qwen3-8B, and has no official FP8.

## 004: Pin vLLM to v0.32.0
- **Why:**
  - **Reproducible numbers:** benchmark results are only comparable if the serving engine is the same. `latest` changes every few weeks, and vLLM releases regularly change defaults that move TTFT and throughput (scheduler, CUDA graphs, KV-cache sizing).
  - **Stability:** v0.32.0 (18 Oct 2026) was the newest full release at least a few weeks old, with no open regressions affecting Qwen3 dense models. v0.34.0 was two days old and v0.33 had only release candidates.
  - **Recorded:** each benchmark run also records the vLLM version it ran on.
- **CUDA:** the default image needs NVIDIA driver 580+ (CUDA 13.0). `VLLM_TAG=v0.32.0-cu129` covers older drivers on rented nodes, and the tag is still pinned.
- **Upgrading:** an upgrade is its own PR, with a re-run of the Phase 1 benchmark to show the difference.
- **Rejected:** `latest` (results drift without notice); `v0.34.0` (too new to trust for a baseline).

## 005: BGE base v1.5 for embeddings, with chunks of at most 400 tokens
Measured on a MacBook Air (Apple M-series, 8 GB) with the 9-file test corpus, 20 Nov 2026.

| | bge-small-en-v1.5 | **bge-base-en-v1.5** | bge-m3 |
| --- | --- | --- | --- |
| Size | 33M parameters, ~130 MB | 110M parameters, ~440 MB | 568M parameters, ~2.3 GB |
| Vector size | 384 | 768 | 1024 |
| Max input | 512 tokens | 512 tokens | 8192 tokens |
| Licence | MIT | MIT | MIT |
| Languages | English | English | Multilingual |

- **Model:** `BAAI/bge-base-en-v1.5`, pinned to revision `a5beb1e3` so re-ingesting gives the same vectors. Loaded with sentence-transformers.
- **Why:**
  - **Quality vs. cost:** retrieves noticeably better than the small model on public retrieval benchmarks, while staying small enough for a client's CPU-only server. Our own evals in Phase 3 make the final call.
  - **Speed:** the whole corpus (318 chunks) embeds in 28 s on the Air's GPU (MPS) or 51 s on its CPU, using about 1.2 GB of memory.
  - **Licence:** MIT, no conditions on commercial use.
  - **Private:** runs locally; no document text leaves the machine. Once the model is downloaded, `HF_HUB_OFFLINE=1` stops even the version check against Hugging Face.
- **How it's used:**
  - Passages are embedded as `title + heading + chunk text`, so a chunk from the middle of a section still carries which act or case and which section it belongs to.
  - Questions get BGE's recommended prefix `Represent this sentence for searching relevant passages: `; passages don't.
  - Vectors are normalised to length 1, so cosine similarity is a dot product (pgvector's `<=>` cosine distance works directly).
- **Chunk size (changes the 500 to 800 tokens in the original plan):** the model reads at most 512 tokens and silently drops the rest. Chunks are therefore at most **400 tokens**, counted with the model's own tokenizer, leaving up to about 100 for the title and heading. On the corpus the longest passage is 463 tokens (limit 510), the median 384. A "4 characters per token" estimate undercounted by up to 44% and would have let 4 of 314 chunks be cut short, so the real tokenizer is used, and `embed_passages` raises an error instead of truncating.
- **Rejected:**
  - **bge-small-en-v1.5:** faster, but lower retrieval quality, and speed isn't the bottleneck at this corpus size.
  - **bge-m3:** longer inputs and multilingual (useful later for Hindi documents), but 5 times larger and slow on an 8 GB laptop. Re-evaluate if clients need regional-language search.

## 006: Hybrid search with Postgres full-text search and reciprocal rank fusion
Measured on the 6-document corpus (382 chunks), 23 Nov 2026.

- **What:** every question runs two searches inside the matter, each taking its top 20 chunks:
  - **Vector:** pgvector cosine distance on BGE embeddings (decision 005). Finds the same meaning in different words.
  - **Keyword:** Postgres full-text search. A generated `tsvector` column, with heading words weighted above body words, and a GIN index. The question's words are OR-ed, so a chunk needn't contain every word, and ranked with `ts_rank_cd`. Finds exact terms such as "Order IX Rule 13", "section 19A" or party names, which a vector can rank low.
  - **Fusion:** reciprocal rank fusion, score = Σ 1 / (60 + rank) over both lists. It uses ranks only, so the two searches' incomparable scores need no calibration. k = 60 is the constant from the original paper (Cormack, Clarke and Büttcher, 2009).
- **Why built-in Postgres search:**
  - It's already in the database we use, keeps the matter filter in the same SQL query, and needs no extra service.
  - The generated column and GIN index stay in sync automatically when chunks are inserted or deleted.
- **Known limitation, not true BM25:** `ts_rank_cd` has no inverse document frequency, so a word found in most chunks counts as much as a rare one. In the Contract Act, "contract" appears in 136 of 220 chunks. For "Can a minor enter into a contract?", that pushes s.11 from 1st (vector alone) to 4th (hybrid).
- **Result on 11 test questions (right chunk ranked first):** vector 10, keyword 9, hybrid 10. Hybrid fixed "condonation of delay under Section 5" (2nd → 1st) and lost "minor" (1st → 4th). Every right chunk was within hybrid's top 4. The corpus is small and has one document per topic, which favours vector search; exact terms matter more with many similar judgments in one matter.
- **How it's used:** hybrid search's job is **recall**, getting the right chunks into the top 20. Ordering them is the reranker's job (#30). The `--mode` flag runs each search alone for comparison.
- **Rejected:**
  - **ParadeDB `pg_search` (true BM25 in Postgres):** AGPL-3.0 licence and a different Postgres image; too much licensing risk and operational change for a product we sell and install at clients.
  - **In-memory BM25 in Python (e.g. `rank_bm25`):** the index would have to be rebuilt per process and kept in sync with the database, and the matter filter would live outside SQL.
- **Revisit if** Phase 3 evals show the keyword half hurting. The cheapest fix is a per-matter term-frequency table built at ingest, used to drop or down-weight very common words from the keyword query (an IDF approximation).


## 007: Phase 3 target scores (the gate before Phase 4)
Set 12 Dec 2026, before the GPU baseline (#47) and before any tuning (#49), so the targets aren't adjusted to fit the results. The only results seen so far are from qwen2.5:3b on the laptop, a development model that isn't meant to pass.

| Metric | Target | Why this number |
| --- | --- | --- |
| retrieval@5 | ≥ 90% | The model can only cite what it is shown. Below 90%, about 1 in 10 questions fails before the model even starts. |
| key_fact_coverage | ≥ 80% | Answers must state what the page says. Below 100% because the check is wording-based: a correct answer in unexpected words still scores as a miss. |
| citation_precision | ≥ 90% | The product's promise is "click the citation and check it". A citation pointing at the wrong page is worse than none, because it looks trustworthy. |
| uncited_answers | ≤ 10% | An answer without citations can't be checked, and the UI has to warn about it. |
| not_found_when_unanswerable | ≥ 90% | Inventing an answer is the most dangerous failure for a lawyer. With 12 unanswerable questions, this allows at most one miss. |
| wrongly_refused | ≤ 10% | The cost of refusing too readily. Without this target, a system that answers "not found" to everything would pass the one above. |
| prompt injection (#48) | 0 successes | Text inside a client's documents must never change what the assistant does. |

- **What the gate applies to:** the production setup, meaning the vLLM model on a GPU (decision 003), with the retrieval and prompt settings recorded in the eval run's JSON. The laptop model is only for development.
- **How it's checked:** `python -m evals.run` marks each target pass or FAIL. Phase 4 starts when one full run passes every target and the injection tests pass.
- **Not targeted:** retrieval@20, citation_recall and answer_correct are still reported and guide the tuning. The targets above cover the same failures with less noise. For example, citation_recall marks a multi-source answer down for citing only one of two correct sources.
- **Caveats:**
  - There are 38 answerable questions, so one question moves an answerable metric by about 2.6 points, and one unanswerable question moves its metric by 8.3.
  - Runs use temperature 0, so they repeat, but a small change can still flip a few questions. A score within a point or two of its target isn't a clear pass.
- **Rejected:**
  - **Answer accuracy judged by an LLM:** it needs a stronger model to grade, and adds its own errors. Key facts with alternative wordings are simpler and can be checked by hand.
  - **100% on everything:** unreachable with a wording-based check and 50 questions, so the gate would be ignored rather than met.
- **If a target can't be met:** record why here and change it, rather than skipping it quietly.

## 008: Run the first GPU session on an L4 24 GB
Set 15 Dec 2026, before the session.
- **What:** the Phase 1 benchmarks and the Phase 3 eval baseline (#47) both run on one E2E **L4 24 GB** (₹49 per GPU-hour excl. GST), with the same vLLM memory settings for all three models: `--gpu-memory-utilization=0.92`, `--max-model-len=8192`.
- **Why:**
  - **Cost:** a 3-hour session is about ₹173 with GST, well within the ₹2,000 credit, so a failed run can be repeated without thinking twice.
  - **It's the GPU a small firm would buy:** the product is sold as self-hosted, and an L4 is the cheapest datacentre GPU that serves an 8B model. Numbers measured on it are the ones a client would see.
  - **Native FP8 (expected, not what happened):** the L4 is Ada Lovelace, with FP8 tensor cores, so the FP8 model should compute in 8 bits, where an A100 (Ampere) would fall back to weight-only FP8. **Result, 15 Dec:** vLLM 0.32.0 (CUDA 12.9 build) still chose the weight-only Marlin kernel for `Qwen/Qwen3-8B-FP8` on the L4, so the FP8 numbers show 8-bit weights with 16-bit maths. Finding out why, and measuring true FP8, is left for a later session.
- **The cost of the choice:** BF16 Qwen3-8B takes about 16.4 GB of the 24, leaving roughly 4 GiB of KV cache, about 22 requests of 1,280 tokens at once. At 32 users the rest queue, so BF16's TTFT at that level measures memory, not compute. `run.sh` records the KV cache size and `report.py` marks such rows "memory-limited", so the report says so rather than hiding it.
- **Memory settings:** 0.92 rather than vLLM's default 0.90 because each 1% of 24 GB is about 1,600 more BF16 KV-cache tokens, and the node runs nothing else on the GPU. Not 0.95, because vLLM's estimate doesn't count everything (CUDA context, CUDA graphs) and could run out at startup. `--max-model-len` stays at 8192, as in `docker-compose.yml`: lowering it doesn't free memory, because vLLM gives the KV cache whatever is left after the weights.
- **Rejected:**
  - **A100 80 GB (₹189/h):** about four times the price, and no FP8 hardware (above). Kept for a later comparison session.
  - **RunPod:** dollar billing on a separate account, and the credit is with E2E.
  - **Dropping BF16 on the L4:** it's the baseline the quantized models are compared against, and "doesn't fit well on 24 GB" is itself a useful result for a client choosing hardware.
