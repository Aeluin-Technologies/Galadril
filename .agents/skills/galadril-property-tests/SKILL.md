---
name: galadril-property-tests
description: >-
  Use for parsers, codecs, graph constraints, state machines, semantic invariants and metamorphic or differential tests with generated counterexamples.
metadata:
  version: "2.0.0"
---

# Property Tests

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Read authoritative contracts and existing test libraries/targets. State an implementation-independent property: roundtrip, canonicalization, idempotence, reference oracle, monotonicity when actually promised, ordering, state-machine safety or metamorphic relation.
2. Generate valid values directly and invalid inputs intentionally; include boundaries, Unicode, numeric precision, missing references, hostile combinations, tenant/revision mismatch and cancellation schedules when relevant. Bound the generators and make seeds reproducible.
3. Use an independent oracle or a small reference model; never duplicate the implementation in assertions. Record shrunk counterexamples as deterministic regressions. Use differential tests only for intentionally equivalent semantics.
4. Candidates: GOL parse/compile/archive deterministic pins, exact integer encoding, failed CAS no activation, rejected import/effect; ESKG allowed endpoints and provenance; pipeline duplicate/replay and route pinning; analytic aggregate partition equivalence for additive measures only; UI coordinator stale epoch never commits (unit state machine, not browser E2E).
5. Run owning Bazel target, demonstrate expected failure where feasible, then correct. Report seed, cases, oracle, rejection paths, limits. Never assume unrelated fields or data distributions obey a convenient algebraic law.

For [Intake](../../../services/intake/AGENTS.md), generate reordered siblings, stale revisions, boundary times and lost acknowledgments. Check stable IDs and settlement against the pinned delivery contract. Generate missing, duplicate and reordered CloudEvents headers and verify strict profile handling. Use independent malformed schema and frame fixtures for shared code. Retain seeds and shrunk examples.

Generate [source lifecycle](../../../platform/registry/src/domain/acquisition/lifecycle.rs) histories with stale tenant revisions, repeated transitions and concurrent edits. Check generation monotonicity, tombstones and route cleanup after failed polls.

## Load on demand

- [GALADRIL_CONTRACTS.md](../../references/GALADRIL_CONTRACTS.md)
- [GOL_REGISTRY.md](../../references/semantics/GOL_REGISTRY.md)
- [VERIFICATION.md](../../references/engineering/VERIFICATION.md)
