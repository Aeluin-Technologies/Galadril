---
name: galadril-distributed-pipelines
description: >-
  Use for Vision, Registry pipeline revisions, Kafka/Redpanda delivery, FastStream, Ray, routing, retries, replay and distributed compute.
metadata:
  version: "2.0.0"
---

# Distributed Pipelines

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Read `platform/pipeline/README.md`, `platform/vision/README.md`, `docs/src/architecture/pipeline_routing.md`, `gol-registry.md` and actual worker implementation. Do not assume a proposed Rust migration or managed Ray is deployed. Map durable log, delivery/ack, admission, compute and effects to real owners.
2. Require trusted tenant/root deployed revision/step, origin binding and signed handoff where the contract requires it. Re-admit before claim and effects; no model-selected handler/credential or caller-provided trusted route.
3. Preserve duplicate/retry/replay semantics, tenant/revision-qualified idempotency and atomic writes/outbox. Completed model-based routing reuses recorded branch/provenance when permitted. Do not claim exactly-once across services without proof.
4. Distinguish single-input streaming steps, explicit forwarding unions and unsupported stateful joins. Respect declared branches, pinned child transfer revisions and no implicit return. Use exact current routing docs and actual validation.
5. Bound admission, queues and native/GPU work; verify Ray model initialization ownership and eviction on failure. Native work may outlive cancellation: retain admission until it exits and discard cancelled results. Release context/resources on every path; measure fairness and context reset.
6. Test duplicate, crash/restart, timeout, revoked scope, wrong tenant, stale revision, transfer, partial outbox and cancellation before/during native work. No live broker or model call unless approved.
7. Deliver failure-mode matrix (state owner, durable record, recovery, test), actual revision pins and remaining gaps.

For [Intake](../../../services/intake/AGENTS.md), trace each sibling from conditional S3 read through the pinned writer, reservation, binary CloudEvents send and manual commit. Interrupt between send and Gateway completion. Verify fencing, fresh authorization and idempotent replay without assuming atomic delivery. Require a verified drain before strict wire transitions. Preserve consumer groups, offsets and journals.

For [source reconciliation](../../../services/intake/src/main/kotlin/galadril/intake/application/Reconcile.kt), race lease expiry, replacement and replica restart. Verify failed teardown fences work. Trace accepted captures through Gateway quarantine into the same Bronze delivery path.

## Load on demand

- [GOL_REGISTRY.md](../../references/semantics/GOL_REGISTRY.md)
- [CONCURRENCY.md](../../references/CONCURRENCY.md)
- [VERIFICATION.md](../../references/engineering/VERIFICATION.md)
