---
name: galadril-observability
description: >-
  Use when adding or reviewing OTLP logs, metrics, traces, SLOs, Weaver contracts or diagnostic signals across backend, Vision, analytics and frontend.
metadata:
  version: "2.0.0"
---

# Observability

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Identify two to four operational questions; inspect existing signals, collector configuration, schemas/Weaver and tests before adding instruments. Do not create another stack or assume a backend by name.
2. Use logs for events/causes, bounded-cardinality metrics for rates/errors/durations/saturation, traces for causal paths; use histograms for latency. Distinguish admission, queue, execution, persistence, browser render and cancellation where useful.
3. Trace actual W3C propagation through ingress, broker, FastStream, Ray and service boundaries. Context/baggage is not authorization. Follow existing versioned semantic conventions and verify Weaver/collector gates when present.
4. Never use raw tenant/user/entity IDs, URLs, payloads, prompts, embeddings or error text as metric dimensions. Restrict audit evidence and retention; strip confidential data before export. Avoid per-frame instrumentation and high-cardinality labels.
5. Cover retry/timeout, deduplication, dead letters, resource saturation, stale-query cancellation and meaningful frontend errors. Verify real emitted signals, failure paths, sampling and collector outages; telemetry failure must obey the owning contract.
6. Set SLOs/alerts from measured baselines and agreed objectives, not invented thresholds. Deliver question→signal→cardinality→validation and runbook action with blind spots.

For [Kotlin Intake](../../../services/intake-kotlin/AGENTS.md), follow trace context across the polling thread, private Rust channel and fresh Kafka exchange. Check absent and malformed carriers, duplicate spans and redaction on retries. Keep endpoint URIs, identifiers and bodies out of labels.

## Load on demand

- [VERIFICATION.md](../../references/engineering/VERIFICATION.md)
- [GALADRIL_CONTRACTS.md](../../references/GALADRIL_CONTRACTS.md)
