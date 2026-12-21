---
name: galadril-engineering
description: >-
  Use for nontrivial Galadril implementation, refactoring or engineering infrastructure; discover existing solutions, preserve contracts and verify changes.
metadata:
  version: "2.0.0"
---

# Engineering

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

## Workflow
1. Read scoped instructions; identify the outcome, bounded context, owner, callers, observable contract and exclusions. For unknown boundaries use context-audit first.
2. Search local implementations, tests, dependencies and generated contracts before designing a new helper. For a new dependency investigate authoritative documentation, release status, license, APIs, transitive scripts, Bazel/pnpm/uv integration and alternatives. Record reuse, wrap, extend or build with reasons; no install by default.
3. Design inward dependency direction (domain → no infrastructure, application → ports, adapters → implementations). Validate wire DTOs into domain types at boundaries; preserve authorization, cancellation, idempotency, errors, telemetry and immutable references. One invariant, one owner. Avoid premature abstraction, unchecked types and compatibility shims without an approved need.
4. Write a failing behavioral or gate test, observe the expected diagnostic; characterize refactors. For docs-only work use consistency/link checks. Implement the smallest cohesive change; retain concurrent edits. Document public contracts in technical English.
5. For code and engineering gate changes, run narrow Bazel targets, `bazel test //...` and applicable gates from `build/quality/README.md`. Preserve exit status and tool logs; verify source identity. Never remove checks or claim success when unavailable.
6. Review diff against scope, tests, failure paths and dependencies. Request code-review if risks warrant. Report outcome, affected contracts, decisions, checks passed/failed/not run and remaining risks.

## Routing
Use property-tests for actual invariants; security for trust boundaries; ontology for GOL; distributed-pipelines for delivery and compute; frontend-engineering for Vue; design-system for shared visual primitives; analytics for query execution. Do not load all specialists.

Follow the [source worker and Bronze boundaries](../../../services/intake-kotlin/AGENTS.md). Extend reviewed readers behind the worker port. Keep reconciliation in Reconcile, Bronze sequencing in Ingest, Kafka in Camel adapters and GOL semantics in Rust. Check strict types, English KDoc and inward Bazel dependencies.

## Load on demand

- [ENGINEERING.md](../../references/ENGINEERING.md)
- [CONCURRENCY.md](../../references/CONCURRENCY.md)
- [VERIFICATION.md](../../references/engineering/VERIFICATION.md)
- [DEPENDENCIES.md](../../references/engineering/DEPENDENCIES.md)
