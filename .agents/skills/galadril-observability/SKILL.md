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

For [Intake](../../../services/intake/AGENTS.md), trace one validated W3C pair through Camel OpenTelemetry2, the private Rust channel, the signed Kafka record and Vision. Test malformed carriers, duplicate spans, cancellation and redaction. Camel owns Kafka polling and settlement. The Rust binding instruments broker processing. Use the Quarkus Micrometer bridge for the fixed route, operations and managed heap. Check the [Weaver units and closed dimensions](../../../platform/telemetry/contracts/registry/intake.yaml) against exported points. Derive counts from the duration histograms. Keep automatic endpoint collection, HTTP listeners and header capture disabled.

Run the [admission and outage scenarios](../../../services/intake/runtime/observability/README.md) for both images. Require positive panels 30–33 and 36 on admitted transfers. Disclose simulated Gateway and Registry peers. Check durable offset progress while disconnected, fresh receipts after restart and the [provisioned Grafana queries](../../../docs/src/operations/intake_dashboard.md). Inspect all instrument names on the service resource and check the complete stored trace for private canaries, including transport events. Distinguish stale cumulative samples from new work. Report signal loss separately from admission or delivery failure.

For [source workers](../../../services/intake/runtime/acquisition/README.md), verify route counts return to baseline after withdrawal. Check exported labels, spans and failures for source IDs, connection aliases, lease tokens and profile data.

## Load on demand

- [VERIFICATION.md](../../references/engineering/VERIFICATION.md)
- [GALADRIL_CONTRACTS.md](../../references/GALADRIL_CONTRACTS.md)
