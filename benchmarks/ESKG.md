# ESKG memory comparisons

This protocol records the retrieval workload before any replacement is scored.
The [design](../docs/src/architecture/eskg-memory.md) defines separate
qualification gates for logic, identity, security and operational recovery.
A retrieval result cannot satisfy those gates.

## Frozen source inputs

Use Galadril `a2be7bb046064c86040136b83f96c89c55a11af2` as the original
implementation. Preserve its pinned HippoRAG version and inference profiles.
Replays use these exact fixture bytes under `tests/e2e/fixtures/`.

| File | SHA-256 | Independent unit |
| --- | --- | --- |
| retrieval.json | `df94b9fbcdb814ab1e71a7e20e4e8c5903b97aa4cebdaaf7489b0d0b11ac1d7d` | Customer |
| retrieval_official.json | `9df1e8a6e6a4d3fedfbbe3e3afe9a147e1587b69dabf1eb82b058bcc4d6cc24b` | Source cluster |
| hotpotqa.json | `1e71dd727afbc15e0ad54dd2218f81a78847edc07129105206a3e631f5339cdd` | Question, with sensitivity to shared documents |

Keep the existing [retail](../tests/e2e/fixtures/RETRIEVAL.md) and
[HotpotQA](../tests/e2e/fixtures/HOTPOTQA.md) selection and thresholds.
Run the three BuildBuddy targets `//tests/e2e:retrieval_benchmark_test`,
`//tests/e2e:official_memory_test` and `//tests/e2e:hotpot_benchmark_test`
with test result reuse disabled. These controls replay previously collected
features and have known outcomes. Never use them as a blind test.

For the long-memory comparison use the
[cleaned LongMemEval release](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/tree/98d7416c24c778c2fee6e6f3006e7a073259d48f).
These are the publisher's LFS object identifiers and byte lengths. The
dataset card declares MIT. Verify the files and permitted use separately
at acquisition. Store source and grader data outside the serving checkout.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| longmemeval_s_cleaned.json | 277383467 | `d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442` |
| longmemeval_m_cleaned.json | 2737100077 | `9d79e5524794a2e6900a3aa9cb7d9152c5a3e8319c9a87c25494ba1eacee495f` |
| longmemeval_oracle.json | 15388478 | `821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c` |

### Information barrier

Follow the [official protocol](https://github.com/xiaowu0162/LongMemEval).
The coordinator owns question identifiers, category, answer, abstention
suffix, evidence session IDs and turn annotations. Generate opaque local
identifiers independent of evidence status. Pass only chronological session
dates and user/assistant turns to ingestion. Issue the question and question
date after ingestion. The retrieval process must never receive the raw
identifier, evidence flags or grader labels. Use separate stores for each
history and each method. Never mix S, M and oracle histories. Oracle contains
selected sessions only and cannot measure retrieval. Use it solely as a
diagnostic upper-context condition. Compare with an annotation-scrambled
input to prove that retrieval is unaffected.

### Registered contrasts

Use all released S and M histories. The primary contrast is the paired
change in mean per-question session Recall@5 between the native walk and
the frozen dense arm on S. M tests scale with the same configuration. Treat
the shared questions as repeated measurements. Report joint success, MRR,
per-category recall and latency separately. Collapse multiple passages in
one session at the highest rank before the session cutoff. For an answerable
case with relevant set R and retrieved set H, score |R ∩ H| / |R|. Missing
predictions, timeout, invalid citations and unexpected refusals score zero.
An empty reference set for an answerable case is a dataset error. Follow
upstream in excluding the 30 abstention cases from retrieval recall. Keep
them in the answer and abstention evaluation, including false assertions,
false refusals, supported answer coverage and uncertainty intervals.

Pair resource measurements by history with alternating method order. Fix
the resampling seed at 255 and use 10,000 paired cluster bootstrap draws.
Report two-sided 95% intervals. Use a single primary superiority test with
a lower bound above zero. Treat scale, subgroups and ablations as exploratory.
The release size fixes sample count. Report achieved interval width and
retain an inconclusive outcome if it cannot separate the effects. Do not
tune on either release. A gain in recall alone cannot justify promotion.
Freeze the model digests, authority profile, candidate and token budgets,
hardware, memory and tail-latency limits in the run manifest before opening
held-out results. Until that manifest is frozen, this remains a workload
definition with no scientific acceptance claim.
