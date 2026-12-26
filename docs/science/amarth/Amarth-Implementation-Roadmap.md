# Amarth implementation roadmap

Draft 1 · standalone delivery plan · no implementation or qualification
claim. Extend the existing Python package and preserve its public behavior.
Keep service wiring closed until independent qualification of all four
components. Use [Architecture](Amarth-Architecture.md) as the boundary
and [Evaluation](Amarth-Evaluation.md) as the evidence protocol.

## Write ownership

Under `platform/amarth/`, each owner controls only the two indicated
subtrees including their own BUILD files, manifests, tests and fixtures.
Separate worktrees begin at a common reviewed revision. The coordinator
alone updates shared workspace dependencies, locks, parent BUILD files,
Gazelle metadata outside these subtrees, public exports and composition.
D5 separately owns the new private `benchmarks/science/amarth_eval/`
subtree. Keep existing private scorers unchanged.

| Owner | Rust | Optional scientific boundary | First failing case |
| --- | --- | --- | --- |
| D1 | `native/graph/` | `adapters/graph/` | An extendible A → B is incorrectly accepted as a canonical unrestricted PAG. |
| D2 | `native/discovery/` | `adapters/discovery/` | A column permutation changes a stable skeleton or erases a second lag. |
| D3 | `native/latent/` | `adapters/latent/` | A rotated latent basis yields a named intervention or an entity from residuals. |
| D4 | `native/inference/` | `adapters/inference/` | A bow receives a point claim or a modified proof passes verification. |
| D5 | `native/reasoning/` | `adapters/reasoning/` | A pure sensor change is promoted to a hidden cause or a truth change alters a proposal. |

## Sequence and executable handoffs

1. **Freeze compatibility.** Characterize existing
   `//platform/amarth/tests:test_study`, `:test_discovery`, `:test_pcmci`,
   `:test_router`, `:test_dowhy` and the examples. Record observed versions,
   corrected values, lag collapse, refusal and invalidation behavior.
   Reject lossy imports into the verified profile. Preserve existing
   numerical limits and native Gateway reader semantics.
2. **D1 publishes the first dependency.** Deliver an independently buildable
   Rust graph crate with fallible scoped variable and revision keys, typed
   domains, ordered endpoint pairs, graph family, premises, lag, study
   binding, work limits, candidate and checked states, immutable accessors
   and validation receipts. Publish accepted and rejected vectors for
   isolates, bows, hidden chronology, selection and circles. Freeze crate
   label and constructors by reviewed commit. D2–D5 import these types
   directly and pin that revision. Before it lands, work on independent
   vectors, numerical routines and isolated adapter tests only. No local
   graph clones, stringly typed substitutes or permissive stubs.
3. **D1 extends validation.** Implement DAG and ADMG checks, d/m-separation,
   MAG maximality and bounded class reconstruction. Compare exhaustive
   small cases with independent enumeration. Add finite unrolling with
   initial history, intervention-stable contraction certificates and
   relational grounding. Prove bounded invariants such as checked edge
   references and preservation of acyclicity by a validated ordering
   with Verus, documenting correspondence and trusted assumptions.
4. **D2 opens discovery.** Implement the CI port, immutable depth snapshots,
   separator receipts and conservative PC-Stable. Verify against oracle
   DAGs and pcalg. Add a strict Tigramite PCMCI+ tensor adapter, then
   FCI, LPCMCI and RFCI comparisons. Qualify score, noise, context and
   relational methods separately by [design](Amarth-Discovery.md).
   RelFCI begins with perspective propagation and oracle conformance.
   No empirical single-network CI promise follows.
5. **D3 models alternatives.** Bind measurement, regime and inclusion
   hypotheses to D1 variables. Return competing explanations, equivalence
   and refutation conditions. Test tetrads, weak loadings, hidden mediator
   versus common cause, label permutations, gain drift and filtering
   without future leakage. Compare linear factors and switching baselines
   before optional CaDRe and TRACE. No automatic latent entity creation.
6. **D4 guards inference.** Implement typed estimands, finite positive DAG
   factorization, selection-free ADMG fixing, independent proof replay,
   obstruction witnesses and bounded-outcome sets. Test front-door bypass,
   wrong-query hedge, failed overlap and undefined conditioning. Add
   verified adjustment and randomized contrasts, then matched DoWhy and
   EconML adapters, mediation, heterogeneity, dynamic strategies,
   simulation and active design under separate capabilities. Mutate
   proof binders, intervention sets and denominators. An unsupported
   theorem remains unavailable.
7. **D5 challenges and scores.** Build a typed discrepancy report covering
   plausibility, supporting observations, required premises, refuters and
   additional measurements. Compare held-out residuals, invariant sets,
   sensitivity and abstention under nulls, omitted causes and shifts.
   Consume D2–D4 published result types via one-way dependencies once
   available. D4 owns intervention feasibility and design calculation.
   D5 requests discriminating evidence and proposes successor revisions.
   No backwards dependency or authority to act. Build blinded evaluation
   jobs outside engine dependency closures.
8. **Coordinator composes a standalone study.** Compare complete runs to
   clean reconstruction under inserts, deletions, protected alternatives,
   stale checkpoints and racing revocations. Run both legacy and opt-in
   profiles on the same permitted data. Preserve their distinct schemas,
   ledgers and caches. Reversion disables the new profile and retains
   historical receipts. Never downgrade a required capability silently.

## Promotion conditions

Every slice starts with a failing behavior or gate test. Use pinned Rust,
strict Python via uv and Pydantic v2, property and differential tests,
fuzzed parsers, mutation checks, dependency boundaries, signed commits
and independent reviews. Run the new subtree tests and existing Amarth
suite with `bazel test --config=remote //platform/amarth/...`, then
`bazel test --config=remote //...` and the
[engineering gates](../../../build/quality/README.md) with the pinned
BuildBuddy configuration. Verify remote execution, coverage source identity
and actual target selection. Do not fall back to local Bazel quotas.
Preserve existing gates, including CRAP, Dryer and Mutator.

Archive configuration and input digests, signed revision, proof scope,
test counts, replay differences, resource profiles, failures and limitations.
Promotion requires independent scientific and security review, verified
wire compatibility, rollback rehearsal and approved study-specific
thresholds. Unpinned external implementations, unsupported designs, missing
isolation evidence and unverified release fences block their capabilities.
A passing library suite does not open host integration.

## Cross-review decisions

The theory and engine drafts agree on one tagged query per operation,
with a successor study for discovered hypotheses. D1 must accept
A → B → C ↔ A as an ADMG and reject it as a MAG. D4 keeps verified
bounds independent of structural disposition, including witnessed failure
of point identification. D3 distinguishes causal states from partitions.
D5 evaluates proposed discriminators without executing them.

Shared contract draft 2 requires both downstream modules to condition
on upstream evidence X unless independence is justified. Test the binary
coupling vector at η of 0, 1/2 and 1 with expected first-partition masses
1/2, 3/5 and 5/7. Compare raw histories through admission before testing
kernel determinism. Compare custody to same-history replay. The remaining
gates concern implementation, verification, independent measurements and
host enforcement. This review grants no execution capability.
