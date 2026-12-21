---
name: galadril-code-quality
description: >-
  Use for CRAP, Dryer duplication, Mutator, test adequacy and structural risk in Rust, Kotlin, Python, TypeScript or Vue; verify language support.
metadata:
  version: "2.0.0"
---

# Code Quality

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Inspect changed executable functions, callers, existing tests and the pinned engineering gate. Capture exact source digest, tool versions and LCOV receipt. Use real coverage from the same revision.
2. Interpret CRAP with measured branch coverage where available, executable lines otherwise. Below 10 meets the objective; 10–30 requires review; above 30 blocks default `crap`. The default also blocks on missing function measurements. CI uses `--warn-high-crap --warn-missing-coverage` for annotations and fails on invalid coverage evidence or failed collection. Read current gate config rather than broadening or relaxing thresholds. Separate zero hits, unmeasured functions and non-applicable declarations.
3. Reproduce anomalies with uncached tests and comparable function-level reports; verify Vue source maps and generated chunks. Do not treat partial coverage as passing.
4. For Dryer, examine whether candidates implement the same invariant and belong to the same owner. For Mutator, isolate bounded critical functions and real Bazel tests; distinguish survivors from equivalent mutants, build failures and timeouts.
5. Improve design or assertions, not merely scores. Keep cohesive functions and meaningful failure tests. Prefer named `const` arrow bindings in TS/Vue as instructed; normal class methods remain valid. No suppression, artificial splitting, tautological test or coverage exclusion.
6. Deliver per-function evidence, affected callers, duplicate candidates, surviving mutants, meaningful fixes, exact command/results and limitations.

For [Kotlin Intake](../../../services/intake-kotlin/AGENTS.md), verify JaCoCo class IDs and Kotlin source receipts. Review synthetic method classification and PIT locations for route equality, MAC length, state transitions and renewal windows. Require independent Rust authentication tests. A killed length mutant cannot establish signature correctness.

## Load on demand

- [QUALITY_ANALYSIS.md](../../references/QUALITY_ANALYSIS.md)
- [VERIFICATION.md](../../references/engineering/VERIFICATION.md)
