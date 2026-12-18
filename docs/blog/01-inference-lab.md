![Private legal AI on a ₹49/hour GPU: Qwen3-8B at three precisions on one NVIDIA L4. ₹36 per million tokens at 4-bit with 32 users; throughput at 32 users: AWQ 376, FP8 296, BF16 179 tokens per second.](images/01-cover.png)

TL;DR: I ran a 4-bit Qwen3-8B on a single NVIDIA L4 in a Delhi data centre. It handled 32 users at once at 376 tokens per second, which works out to about ₹36 per million output tokens if the GPU stays busy. The full 16-bit version of the same model was much slower, cost twice as much per token, and could only fit 17 of the 32 users in memory at once, so the rest had to queue. The whole experiment cost me ₹116.

## Why I ran this

I'm building PrivateCounsel, an open-source assistant for Indian law firms. You upload your case files, ask a question in plain English, and get an answer that cites the exact page it came from. The first objection from any lawyer is that they can't send client documents to a foreign AI company, so the model has to run on hardware the firm controls, ideally in an Indian data centre.

That leads to the question a managing partner will ask before anything else: what does running it yourself actually cost, and will it be fast enough? Most published benchmarks use H100s and dollar prices. I wanted numbers for a GPU a small firm could afford, in rupees.

## The setup

I tested one model at three precisions, so the only thing that changed between runs was how the weights are stored.

| Item | Choice |
| --- | --- |
| Model | Qwen3-8B (Apache 2.0): BF16 (16-bit), FP8 (8-bit) and AWQ (4-bit), all official Qwen releases |
| GPU | 1× NVIDIA L4, 24 GB, on E2E Networks, Delhi-NCR |
| Price | ₹49/hour on-demand, before 18% GST |
| Serving engine | vLLM v0.32.0 (CUDA 12.9 build), in Docker |
| Load test | `vllm bench serve`: 1,024-token prompts, 256-token answers, at 1, 8 and 32 concurrent users |

I picked Qwen3-8B because it's Apache 2.0, you don't need approval to download it, and Qwen publishes all three precisions itself, so I wasn't comparing one team's quantization against another's. The L4 was less of a choice. It was the only GPU on E2E I could launch with the credit I had (more on that later).

The scripts and raw results are in the repo if you want to rerun any of it.

I launched the node at 13:43 and gave myself a hard stop at 16:45, partly for the budget and partly because on E2E, powering a node off doesn't stop the billing. You have to delete it. The first AWQ numbers came back about half an hour in, and watching 44 tokens a second stream out of a card that costs ₹49 an hour was the point where this stopped feeling like a side project. The whole session took about an hour and forty minutes, and I deleted the node as soon as the results were safely on my laptop.

## Results

| Precision | 1 user (tokens/s) | 32 users, total (tokens/s) | 32 users, median time to first token | ₹ per million output tokens\* |
| --- | --- | --- | --- | --- |
| AWQ (4-bit) | 44 | 376 | 2.0 s | ₹36 |
| FP8 (8-bit) | 28 | 296 | 2.6 s | ₹46 |
| BF16 (16-bit) | 16 | 179 | 26.7 s | ₹76 |

\*At full load, before GST. See the caveats below.

For one lawyer, AWQ feels instant. The first word shows up in about 0.3 seconds and the text streams at 44 tokens a second, faster than anyone reads.

It also shares well. With 8 people asking at once, each still got around 30 tokens a second. At 32 the total climbed to 376 tokens a second, but the first word took about 2 seconds to appear, because the GPU was busy processing 32 long prompts at the same moment. Memory wasn't the limit there.

Overall, the 4-bit model was nearly three times faster than full precision for a single user, about twice as fast at 32 users, and roughly half the cost per token.

The reason is memory bandwidth. To generate each token, the GPU has to read the model's weights out of memory: about 6 GB for AWQ, 9.5 GB for FP8 and 16 GB for BF16. The L4's bandwidth is modest, so the less there is to read, the faster it goes.

## What surprised me

### FP8 wasn't really running as FP8

The L4 is an Ada Lovelace card with FP8 support in hardware, so I expected FP8 to win. It came second. The vLLM logs showed it had taken a weight-only path through the Marlin kernel: weights stored in 8 bits, maths done in 16. That saves memory but doesn't speed up the compute, and AWQ still has less to read per token, so AWQ beat it. I haven't worked out yet why vLLM chose that path on this card. For now, my takeaway is to check the logs for what the engine actually ran, because it may not be what you asked for.

### BF16 ran out of room

The 16-bit model takes about 16 of the L4's 24 GB, which leaves little space for the KV cache, the memory that holds each conversation in progress. Only 17 requests fit at once. At 32 users the rest had to queue, and the median wait for the first word went up to 26.7 seconds. AWQ, with its smaller weights, could hold 71 requests at once. On a GPU this size I wouldn't run the full-precision model for more than a handful of users.

### Getting a GPU in India was the hardest part

I planned this on an L40S. My request sat for a few weeks before E2E told me they had no L40S stock. They offered A100s instead, but launching one needed about ₹4,500 of prepaid credit (a day's worth), and I had ₹2,000. The L4 was the card I could actually start. If you're promising clients that their data never leaves India, plan for this: in my experience, GPU capacity was much harder to get than the price lists suggest.

## Does 4-bit hurt the answers?

Speed doesn't matter if the answers get worse, so in the same session I ran my evaluation set against all three versions through the full retrieval pipeline. It has 50 questions about public Indian legal documents, each with a known answer and source page, plus 8 prompt-injection attacks.

All three passed the same 5 of my 7 targets, and AWQ's scores were close to the other two. That lines up with the "Give Me BF16 or Give Me Death?" paper, which found 4-bit weight-only quantization to be the most cost-efficient option for this kind of deployment.

The two targets they all missed point at my pipeline rather than the model's precision, since they fail the same way at every precision. Citation precision was 84%: sometimes the model cited an Act's table of contents instead of the section itself, and a few pages in my answer key were too strict. And one injection attack got through, a piece of text inside a document pretending to be a system message. I need to fix that before any firm touches this.

## Caveats

The ₹36 figure assumes the GPU is busy all the time. A law firm's traffic comes in bursts during office hours, so the real cost per token will be several times higher. GEICO's engineering blog has a good write-up on how idle time inflates the effective price.

I also tested one GPU, one model and one prompt shape (1,024 tokens in, 256 out). Long contract reviews, or a different card, will behave differently. And because FP8 ran in fallback mode, those numbers don't tell you what native FP8 would do on an L4.

## What's next

First I'll fix the two failing targets: block that injection, and stop the retriever from favouring table-of-contents pages. Then I'll rerun the evals on the same L4 to check the fixes worked. After that comes packaging, so a firm can install the whole thing (web app, retrieval and vLLM) on its own server with one command.

So far, my answer for a small Indian firm is that private AI is affordable as long as you quantize. A 4-bit 8B model on a ₹49/hour GPU is fast enough for a team and cheap enough to run through the working day. The harder problems are getting GPU capacity at all, and making the answers trustworthy.

Would I recommend this setup to a small firm today? For a team of up to around 30 people, yes. AWQ on an L4 is where I'd start. I wouldn't run the full-precision model on a card this size, and I wouldn't promise anyone an Indian data centre until I'd checked the GPU is actually in stock. I'm more confident about the hardware side than I expected to be when I started. The part that still worries me is trust: a lawyer will put up with a slow answer, but not a wrong citation.

The code, benchmark scripts and raw results are on GitHub: [github.com/manassri3010/privatecounsel](https://github.com/manassri3010/privatecounsel). If you've run something similar on other hardware, I'd like to compare notes.

## References

- [vLLM documentation](https://docs.vllm.ai/)
- [Qwen3-8B on Hugging Face](https://huggingface.co/Qwen/Qwen3-8B)
- ["Give Me BF16 or Give Me Death"? Accuracy-performance trade-offs in LLM quantization (arXiv)](https://arxiv.org/html/2411.02355v3)
- [GEICO Tech: When "cheaper" LLM hosting gets expensive](https://www.geico.com/techblog/when-cheaper-llm-hosting-gets-expensive/)
- [E2E Networks GPU pricing](https://www.e2enetworks.com/)
