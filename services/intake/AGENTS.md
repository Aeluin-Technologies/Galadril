# Intake

Camel Quarkus and Kotlin own the single Bronze implementation. Default to JVM. Opt into Native only with evidence for the selected readers, architecture and workload. Keep shared Rust libraries and bindings. Never introduce a second consumer implementation or dual publication.

Before switching contracts, pause producers, drain earlier records through the existing groups and verify durable effects. Preserve service identities, offsets, journals, outstanding permits, leases and immutable publications. Never reset offsets to replay incompatible records. Block rollout on unresolved admission or delivery discrepancies.

## Source acquisition

- Read the [acquisition runbook](ACQUISITION.md) and the specific reader's contract. The [catalog](../../platform/ingestion/catalog/README.md) provides discovery metadata. Check [Gateway policy](../gateway/src/domain/source_policy.rs) for installed readers, tenant grants and version pins. Verify runtime compatibility and qualification independently.
- Run `--acquire` as a separate [worker](acquisition/worker/README.md) per tenant and credential domain. Enforce quotas, read-only profiles and egress restrictions outside Camel. No Bronze keys, direct raw writes or Kafka publication. Keep endpoints and credentials local. Reject untrusted expressions, redirects and arbitrary paths.
- [Reconcile](src/main/kotlin/galadril/intake/application/Reconcile.kt) owns route turnover. Retire obsolete generations before dispatch. A desired assignment alone cannot authorize a read. Fence dispatch after failed cleanup. Bind [private route templates](acquisition/camel/README.md) only to reviewed readers. Probes must never ingest.
- Require a current lease, source generation, authorized owner and immutable GOL destination for [Gateway capture](../gateway/src/application/usecases/uploads.rs). Test revocation and expiry during reads, stale completions and duplicate captures. Preserve inspection, quarantine, promotion and subsequent permit checks. Keep large artifacts in object storage.
- Report the exact read operation and evidence per JVM and Native build. Distinguish fixtures, protocol simulators, snapshots, live providers and delivery through Vision. Document missing permissions, licenses or hardware and unsupported operations.

## Execution and delivery

- [IntakeMain](src/main/kotlin/galadril/intake/composition/IntakeMain.kt) without arguments starts the provisioned consumer. Use `--preview` and `--verify-gol` only for isolated checks. Neither exercises live delivery.
- [Ingest](src/main/kotlin/galadril/intake/application/Ingest.kt) owns Bronze sequencing after storage notification. [Rust bindings](bindings/src/ports.rs) use a private process channel and [shared Bronze library](../../platform/ingestion/bronze/README.md) for storage evidence, Gateway requests, publication resolution and batch preparation. Keep canonical GOL validation in Rust. Neither Camel nor interop provides security isolation. Preserve Gateway and Loth authority.
- Verify the original object evidence and pinned tenant, pipeline, revision and source. Prepare the complete object before sending. Renew the reservation before the first send and at the record or elapsed-time limit. Distinguish terminal denials from unavailable dependencies. On uncertain settlement fence the poller, prevent later commits and replay with fresh authorization. Commit only after every sibling settles. Stable IDs can repeat across the broker and journal boundary.
- Require [Gateway v2](bindings/src/gol.rs) on every permit request. Each grant must include a validated binding consistent with the read projection. Fail closed on missing or changed bindings without downgrading. Recheck live authority even when projections match.
- [KafkaLane](src/main/kotlin/galadril/intake/adapter/KafkaLane.kt) must preserve the [Vision binary CloudEvents 1.0 profile](../../platform/vision/rust/CLOUDEVENTS.md). Require all five profile headers exactly once and match `ce_id` to the authenticated key. The [delivery MAC](../../platform/ingestion/delivery/lib.rs) covers topic, key, tenant, pipeline, revision and the complete Avro frame. CloudEvents and trace headers grant no authority. Verify live Vision admission independently.

## Ownership and trust

- Keep the Snappy directory private to each process. Test compressed S3 events on both images with the [read-only container profile](runtime/image.sh). A small uncompressed notification cannot establish compatibility with the deployed relay.
- Enforce inward dependencies with Bazel visibility and architecture tests. Keep domain invariants in pure Kotlin and use cases and ports in the application. Confine Camel routes, exchanges, transport DTOs and persistence to adapters. Wire Quarkus and CDI in the composition root.
- Keep routes internal and code-owned. No public ingress, user-defined routes, dynamic evaluation or arbitrary endpoint URIs. Treat headers, notifications and plugin data as untrusted. Validate size, identity and destination before use.
- Gateway owns admission. Fail closed on missing, stale or mismatched tenant, delegation, object or deployment evidence. Preserve read and publish authorization, stable identities, idempotent replay and durable acknowledgment semantics. Consume authorized, revision-bound contracts. Never reimplement GOL parsing, compilation, policy or admission.

## Kotlin contracts

- Prefer immutable values, exhaustive sealed outcomes and validated constructors. Normalize Java platform types at adapters. Reject `!!`, unchecked casts, lossy conversions, ignored results and unjustified suppressions. Check ranges and precision before conversion.
- Map expected failures to typed errors. Contain framework exceptions at boundaries, preserve cancellation and propagate unexpected failures to supervision. Avoid detached tasks. Bound queues, retries, deadlines, memory and concurrency per tenant. Keep blocking work off event loops.
- Avoid dangerous APIs and unsafe interop. At any foreign interface validate lengths, ownership, lifetimes and error conventions. Never expose native handles to the domain. Keep OTLP signals bounded and free of payloads, secrets and raw identifiers.
- Write technical English KDoc for public contracts, including invariants, failure modes, side effects and safety obligations such as resource ownership, thread confinement and cancellation where applicable.

## OTLP ownership

- Follow the [Intake runbook](../../docs/src/operations/intake_dashboard.md) and [Weaver registry](../../platform/telemetry/contracts/registry/intake.yaml). The managed Camel OpenTelemetry2 tracer starts one internal span per dispatch. Propagate only validated W3C fields across the binding. Keep vendor state out of storage. Never capture endpoint URIs, Kafka keys, payloads, grants or exception text.
- The Rust binding owns Kafka consumer and object spans and both messaging metrics. Keep route, connector, permit, process channel and heap observations on the Quarkus Micrometer bridge. Count attempts from histogram counts. Use fixed operation and outcome sets. Keep HTTP listeners, automatic binders and extra registries disabled.
- Keep the binding subscriber restricted to reviewed targets. A transport span event can carry the full S3 path even if URL attributes are removed. Check for private payload and header canaries in the complete stored trace.
- Verify OTLP on both images with [the admission and outage scenarios](runtime/observability/README.md). Check positive Grafana panels 30–33 and 36 during admitted transfers, offset progress during a Collector outage and fresh receipts after recovery. Compare cumulative counts per instance and start time. Identify simulated authorities explicitly.

## Verification

Use only pinned Bazel targets with BuildBuddy remote execution for builds, tests, lint, documentation and coverage. No Gradle, Maven or local fallback. Follow the [engineering gates](../../build/quality/README.md). Start with negative tests and use property tests for invariants. Verify Kotlin source identity and account for synthetic JVM bytecode separately. Report unavailable checks and unmapped code explicitly. Never silently skip a gate or weaken a threshold.

Compare JVM and Native under equal security, acknowledgment and telemetry guarantees. Keep independent sender and receiver fixtures for shared code. Report binding, runtime smoke, integration, adversarial and performance evidence separately. Prefer [focused runtime checks](../../.agents/references/engineering/VERIFICATION.md). Run long E2E only with explicit authorization and report unexecuted scenarios.
