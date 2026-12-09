---
name: galadril-context-audit
description: >-
  Use before unfamiliar Galadril architecture or cross-service analysis to trace entry points, invariants, dependencies and change impact; discovery only.
metadata:
  version: "2.0.0"
---

# Context Audit

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Identify scope and source of truth; begin with local contract docs, then resolve symbols, callers, tests and build targets. Search progressively, following imports and concrete execution paths, not file names alone.
2. Map bounded contexts, ports, re-exports, concrete adapter dependencies and the composition root. Trace success, deny, timeout, cancellation, retry and deferred effects. Map inputs, outputs, invariant owner, trust, transaction, tenant, authorization, immutable revision, lineage and telemetry propagation.
3. Record enforced vs assumed vs not found vs unknown; locate concrete checks downstream. Distinguish docs, source, fixtures and real-service runtime evidence.
4. For impact analysis, map direct and transitive consumers, generated schemas, plugin extensions, migration/deployment effects and compatibility constraints. Do not claim completeness when dynamic discovery or external services are unavailable.
5. Report boundary/call graph with `path:line`, affected contracts, contradictions and next evidence. No severity rating or implementation unless separately requested. Pass the evidence to security or engineering as needed.

## Load on demand

- [ENGINEERING.md](../../references/ENGINEERING.md)
- [VERIFICATION.md](../../references/engineering/VERIFICATION.md)
