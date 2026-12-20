# Kotlin Intake

The target is one Bronze engine built with Kotlin and Camel Quarkus. During preparation [Rust Intake](../intake/README.md) remains authoritative. Keep the scaffold isolated. Do not migrate behavior, connect live sources, enable parallel delivery or change deployment.

## Ownership and trust

- Enforce inward dependencies with Bazel visibility and architecture tests. Keep domain invariants in pure Kotlin and use cases and ports in the application. Confine Camel routes, exchanges, transport DTOs and persistence to adapters. Wire Quarkus and CDI in the composition root.
- Keep routes internal and code-owned. No public ingress, user-defined routes, dynamic evaluation or arbitrary endpoint URIs. Treat headers, notifications and plugin data as untrusted. Validate size, identity and destination before use.
- Gateway owns admission. Fail closed on missing, stale or mismatched tenant, delegation, object or deployment evidence. Preserve read and publish authorization, stable identities, idempotent replay and durable acknowledgment semantics. Consume authorized, revision-bound contracts. Never reimplement GOL parsing, compilation, policy or admission.

## Kotlin contracts

- Prefer immutable values, exhaustive sealed outcomes and validated constructors. Normalize Java platform types at adapters. Reject `!!`, unchecked casts, lossy conversions, ignored results and unjustified suppressions. Check ranges and precision before conversion.
- Map expected failures to typed errors. Contain framework exceptions at boundaries, preserve cancellation and propagate unexpected failures to supervision. Avoid detached tasks. Bound queues, retries, deadlines, memory and concurrency per tenant. Keep blocking work off event loops.
- Avoid dangerous APIs and unsafe interop. At any foreign interface validate lengths, ownership, lifetimes and error conventions. Never expose native handles to the domain. Keep OTLP signals bounded and free of payloads, secrets and raw identifiers.
- Write technical English KDoc for public contracts, including invariants, failure modes, side effects and safety obligations such as resource ownership, thread confinement and cancellation where applicable.

## Verification

Use only pinned Bazel targets with BuildBuddy remote execution for builds, tests, lint, documentation and coverage. No Gradle, Maven or local fallback. Follow the [engineering gates](../../build/quality/README.md). Start with negative tests and use property tests for invariants. Verify Kotlin source identity and account for synthetic JVM bytecode separately. Report unavailable checks and unmapped code explicitly. Never silently skip a gate or weaken a threshold.
