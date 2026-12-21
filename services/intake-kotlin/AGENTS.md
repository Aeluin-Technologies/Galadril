# Kotlin Intake

Goal 2 implements the Kotlin Camel Quarkus Bronze engine. Retain [Rust Intake](../intake/MIGRATION.md) as the comparison oracle until Goal 4. Use separate fixtures for each engine. Never run both on one live stream, deploy, or infer cutover readiness from a build.

## Execution and delivery

- [IntakeMain](src/main/kotlin/galadril/intake/composition/IntakeMain.kt) without arguments starts the provisioned consumer. Use `--preview` and `--verify-gol` only for isolated checks. Neither exercises live delivery.
- [Ingest](src/main/kotlin/galadril/intake/application/Ingest.kt) owns sequencing. Extend the acquisition port for new sources. [Rust bindings](bindings/src/ports.rs) use a private process channel and [shared Bronze library](../../platform/ingestion/bronze/README.md) for storage evidence, Gateway requests, publication resolution and batch preparation. Keep canonical GOL validation in Rust. Neither Camel nor interop provides security isolation. Preserve Gateway and Loth authority.
- Verify the original object evidence and pinned tenant, pipeline, revision and source. Prepare the complete object before sending. Renew the reservation before the first send and at the record or elapsed-time limit. Distinguish terminal denials from unavailable dependencies. On uncertain settlement fence the poller, prevent later commits and replay with fresh authorization. Commit only after every sibling settles. Stable IDs can repeat across the broker and journal boundary.
- [KafkaLane](src/main/kotlin/galadril/intake/adapter/KafkaLane.kt) emits binary CloudEvents 1.0. Preserve exact payload bytes including Avro framing. The [delivery MAC](../../platform/ingestion/delivery/lib.rs) covers topic, key, tenant, pipeline, revision and payload. CloudEvents attributes, content type and trace headers grant no authority. Require independent Vision checks and current admission.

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
- Rust owns Kafka consumer and object spans and both messaging metrics. Keep route, connector, permit, process channel and heap observations on the Quarkus Micrometer bridge. Count attempts from histogram counts. Use fixed operation and outcome sets. Keep HTTP listeners, automatic binders and extra registries disabled.
- Keep the binding subscriber restricted to reviewed targets. A transport span event can carry the full S3 path even if URL attributes are removed. Check for private payload and header canaries in the complete stored trace.
- Verify OTLP on both images with [the private failure scenario](runtime/observability/BUILD.bazel) and [the Vision workload](../../tests/e2e/README.md#bronze-comparison). Confirm offset progress during a Collector outage, fresh receipts after recovery and actual provisioned Grafana queries. Compare cumulative counts per instance and start time.

## Verification

Use only pinned Bazel targets with BuildBuddy remote execution for builds, tests, lint, documentation and coverage. No Gradle, Maven or local fallback. Follow the [engineering gates](../../build/quality/README.md). Start with negative tests and use property tests for invariants. Verify Kotlin source identity and account for synthetic JVM bytecode separately. Report unavailable checks and unmapped code explicitly. Never silently skip a gate or weaken a threshold.

Compare [Rust, JVM and Native workloads](../../tests/e2e/README.md) under equal security and acknowledgment guarantees. Keep independent sender and receiver fixtures for shared code. Report binding, runtime smoke, integration, adversarial and performance evidence separately. A common defect can survive differential testing.
