---
name: galadril-ai-evaluation
description: >-
  Use for Scribe RAG, Eru extraction, inference models, embeddings, ranking, identity resolution, causal ML, forecasting or agent/tool evaluation.
metadata:
  version: "2.0.0"
---

# Ai Evaluation

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. State task contract, user outcome and baseline. Inspect existing harnesses and fixtures; pin model/weights, prompt, code, runtime, data split, source/ontology/pipeline generations, inference configuration and seeds. Protect held-out sets and tenant boundaries.
2. Choose appropriate measures: extraction precision/recall and schema validity, Recall@k/ranking/provenance, entity-resolution errors, task success/tool accuracy, forecast MAE or scale-aware metrics, pinball loss and empirical interval coverage by horizon/slice. Distinguish confidence, predictive interval, quantiles and causal estimands; predictive fit is not causal identification.
3. Evaluate temporal leakage with rolling origin, multi-scale/group consistency when promised, missingness and distribution shift. For causal workflows state assumptions, identification and sensitivity; compare suitable controls, not invented probabilities.
4. Test authorized/denied evidence, prompt injection, ambiguous/empty sources, stale pins, timeout/partial errors, hallucinated citations, tool refusal and side-effect authority. A model suggestion cannot grant access or mutate graph.
5. Pair quality with latency, cost, resource usage and failure slices. Report uncertainty, sufficient samples and calibration; no claim of significance or universal generalization from a small run.
6. Run actual evaluation harness and deterministic Bazel checks; record model/data lineage, reproducible commands, paired failures and limitations. Do not disclose raw sensitive fixtures.

## Load on demand

- [FORECASTING.md](../../references/analytics/FORECASTING.md)
- [VERIFICATION.md](../../references/engineering/VERIFICATION.md)
