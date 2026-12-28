# Cooperation between scientific engines

Design revision 1. This supplements the [investigation contract](README.md) and
its [qualification gates](qualification.md). All new paths start disabled.
The [paired evaluation plan](cooperation-protocol.md) separates the effect
of additional information from the effect of using that information better.

## Baseline and owner boundaries

Audit at Galadril `e1e7c934bd2d9af40a163aad5d405c45a2fe75ef`.

| Owner | Existing evidence | Missing link |
| --- | --- | --- |
| Vision | [Runner](../../../../platform/vision/src/galadril_vision/causal/runner.py) publishes a GOL-protected cached run and execution result with psycopg. [Execution fence](../../../../platform/vision/src/galadril_vision/connectors/postgres/sql/005_execution_lease_fence.sql) checks the lease and transaction ID. | A second connection to the Rust journal cannot share that commit. A cache hit alone cannot authorize historical influence. |
| ESKG | [PostgreSQL](../../../../platform/eskg/postgres/src/postgres.rs) owns its SQLx transaction. Record, activate and read have distinct semantics. ReadCurrent needs an authenticated settled head. | Bind an activation to one admitted execution. Ensure a pending correction blocks reuse. Journal evidence stays private. |
| GOL | [Dossier](../../../../platform/eskg/science/README.md) binds three separately sealed roles, their common receipt, dependencies and result. | This covers study.estimate.v1 only. A refusal, association, partially oriented graph or failed computation needs a separate profile. No fabricated estimate. |
| LI | [Population handoff](../../../../platform/amarth/tests/population/README.md) retains joint assignments and multiplicities with GOL read and release. | Its tests use controlled grants. A conditional sensitivity analysis still needs calibrated linkage and compatible likelihoods for marginal inference. |
| Amarth | [Investigation](../../../../platform/amarth/INVESTIGATION.md) preserves competing proposals, challenges and predecessor commitments. | A second study of overlapping data measures revision. Independent validation requires new environments. |

### P0. One durable scientific decision

Let C commit to the complete authenticated Command, including domain, tenant,
subject, request, prior head h, active epoch e, definition and input cut.
Let V bind the execution key, publication revision, tenant, attempt, lease and
admission digest. The trusted owner verifies the relation between V, C and
the reviewed bytes before lookup, including on recovery. Keep lease secrets
out of the journal. Distinguish the stable logical execution from a temporary
attempt. A replacement attempt needs fresh custody and exact replay checks.
The stable request commits to the execution, command, correlation, tenant,
pipeline, step, revision, admission, payload and cache key. The journal
envelope binds that request to every other field of C. Keep the existing
closed success receipt (status and cache key, 4 KiB maximum). Store the
activation anchor privately on the same execution row. It covers the command
and position. A marker grants neither completion status nor disclosure.

Record(C) may durably create pending work. For a fresh completion R, require

    publish(C,V,R) = authorized_past ∧ authorized_now ∧ live(V)
                     ∧ epoch = e ∧ head = h ∧ pending(C)
                     ∧ verify_GOL(C,R) ∧ verified_execution_binding(C,V)
    commit ⇒ (new_head, proof, postings, delivery_intent, execution_marker,
              execution_result) become visible together.
    refusal before commit ⇒ state_after = state_before.

Use one private PostgreSQL transaction, in domain-lock then execution-lock
order, under forced RLS. Recheck the historical and present permit after
writing the result, before commit. Bind the execution receipt to the exact
activation, including its position and anchor. A lost acknowledgement permits
a fresh, exact read and reconciliation only. A historical replay cannot mark
a new execution. A conflicting marker or missing half is a refusal. A settled
read requires a fresh authoritative head and all roots. No cache fallback,
parallel authoritative write or plugin-controlled SQL. A crash before commit
retains the input obligation. A crash after commit retains one receipt.
Only the pending-to-active transition may acquire an empty marker. Require
both Vision fence functions to return true, recheck the lease and verify
durable forced RLS on the execution table. Discard a cancelled or ambiguous
connection. Reconciliation reads both halves under a fresh guard. It never
reconstructs a missing marker from a recovered activation. The bounded
study profile records the input after the provider has produced its proof.

Two independent commits admit either half-state. An outbox alone is useful
for delivery after publication but cannot enforce atomic visibility to a
local execution reader. A shared transaction pays one bounded row-lock wait
and O(bytes + occurrences) verification and indexing work, with the existing
1 MiB field and 1,024 posting limits. Refuse oversize inputs. No truncation.
Keep provider execution outside locks. Verify lock ordering against existing
writers, interrupt before and after each stage and race competing attempts.

For a revocation, every authorized writer must close admission durably,
fence in-flight work, advance the epoch, reconcile SpiceDB and acknowledge
effects before reopening. Serialize the final disclosure separately. An
unavailable writer, unacknowledged remote recipient or unknown commit keeps
the affected scope closed. A database lock alone proves no such distributed
property. Test grant loss during selection, inference, commit, queued delivery
and final read. Require indistinguishable public outcomes for equal authorized
projections under the same random tape, including denials, order, budgets,
normalizers and caches. Analyze timing and resource contention separately.

### P1. Admit scientific context before search

For subject s, valid time t and known time k, construct the authorized
projection A(s,t,k) of occurrence roles, units, identities, graph revisions,
negative reads and dependencies. Include only recorded revisions known by k,
applicable at the requested valid time, under both historical and current
rights. Check read, influence, bridge, purpose and destination independently.
For each candidate record its full ancestry and all paths that affected
selection, even when excluded from the statistical fit. No retrieval score
is a likelihood. Never use withheld labels or a future correction.

* [SoCK](https://journals.sagepub.com/doi/full/10.3233/SSW260004) motivates
  graph-specific provenance. [Paths to Causality](https://arxiv.org/abs/2506.08771)
  motivates proposing relevant subgraphs. Require an independent mandate for
  each hard restriction. [Bang and Didelez](https://proceedings.mlr.press/v275/bang25a.html)
  motivate audited tiers under latent ambiguity. A valid tier forbids backward
  influence only under the specified time semantics. An uncertain assertion
  creates a rival. A conflict with a hard premise suspends that profile.
* [Maier et al.](https://arxiv.org/abs/1309.6843) and
  [Lee and Honavar](https://proceedings.mlr.press/v115/lee20a.html) motivate
  a declared relational perspective, roles, cardinality, path limit and
  aggregation rule. Preserve shared units and multiple paths. Split on
  connected sampling clusters. Refuse iid tests on dependent flattened rows.
  Bound fan-out b and depth d before enumeration, since a root can induce
  O(b^d) paths. Verify schema and rights at each hop.
* Compare the unconstrained model and admissible restricted models, preserving
  endpoint marks, lag and ambiguity. Report which premise changes the
  identification functional or obstruction. Use existing scientific providers
  and independent Rust replay within its supported fragment. A set of graphs
  yields one effect only with a common target and valid common identification
  or a justified mixture. Otherwise retain per-graph conclusions.

### P2. Propagate linkage uncertainty without evidence cycles

Let L denote linkage evidence, Y scientific observations, π a joint partition
and θ model parameters. Default to the modular cut

    p_cut(π,θ | L,Y) = q_LI(π | L) p(θ | Y,π).
    μ = Σπ qπ μπ
    Var = Σπ qπ [vπ + (μπ − μ)²].

Use the moment equations only for complete normalized calibrated laws over
the same scientific target with conditional means μπ and variances vπ.
These variances must describe the same random quantity in each world.
Standard errors from overlapping samples alone do not meet that condition.
A change of unit population, a missing partition or an incompatible likelihood
blocks this summary. Retain all assignment occurrences, support failures and
sensitivity ranges. Never multiply marginal pair probabilities to reconstruct
a partition. Work scales with distinct worlds times the provider cost.

[Guha, Reiter and Mercatanti](https://arxiv.org/abs/2002.09119) study joint
linkage and causal inference under specific models. For isolated simulations
only, compare the cut with [semi-modular inference](https://proceedings.mlr.press/v108/carmona20a.html)

    pη(π,θ' | L,Y) ∝ q_LI(π | L) p(θ' | π) p(Y | π,θ')^η,
    pη(π,θ | L,Y) = ∫ pη(π,θ' | L,Y) dθ' p(θ | Y,π).

Use a proper compatible generative model, explicitly account for shared
features or refuse, and test misspecification. η=0 preserves the cut.
η=1 corresponds to joint updating only under that factorization. No
result, derivative, calibration label or retraining signal flows from
Amarth to LI. The simulation owns no write capability. Compare missed
links, false merges and effect bias together.

### P3. Reuse, select and challenge

A prior mechanism can be proposed by [evidence matching](https://proceedings.mlr.press/v268/seng25a.html).
Require compatible question, units, design, measurement, support, environment
and provenance before reuse. Distinguish independent observations, inherited
roots and disjoint innovations. Invalidate descendants on correction or
revocation, preserve alternatives with independent supports and compare
recomputation to the full oracle. A new period alone is no new environment.
Use [JCI](https://jmlr.org/papers/v21/17-123.html) for explicit context
assumptions, [ICP](https://arxiv.org/abs/1501.01332) for suitable invariance
tests and [transportability](https://arxiv.org/abs/1503.01603) to justify a
transfer formula. Failure to detect shift cannot establish invariance.
Retain local, transported and incompatible estimates separately.

Gate methods on graph family, design, overlap, dependence, hidden variables,
data type and resource limits. Among eligible actions minimize predicted
loss plus resource cost under a frozen rule trained only on disjoint
environments. Include abstention. Compare deterministic routing, all
affordable eligible methods and a learned ranker with nested validation.
[AutoCD](https://proceedings.mlr.press/v246/chan24a.html) and its
[implementation](https://github.com/Gerlise/AutoCD) motivate a tuning
control. A proxy score cannot validate direction. Combine compatible
estimands only with a dependence-aware model. Preserve disagreements.
Keep exploration and confirmatory samples disjoint.

### P4. Plan measurements and prove bounded invariants

For eligible discriminators a, cost c(a,n), material alternatives Hδ,
and family-adjusted tests T, seek

    min c(a,n) subject to inf over h in Hδ of Power_h(T_a,n) ≥ 0.8
                      and family error ≤ 0.05 and c(a,n) ≤ budget.

Declare the null, minimum material separation δ, uncertainty set, units,
cluster structure, design and multiplicity before collection. Use lower
simultaneous lower bounds over a declared finite family or prove a uniform
bound. Validate the selected plan on independent simulations. Charge
screening and missingness. Bounded search exhaustion leaves equivalence
undecided unless independently proved. No
intervention is executed. [Callahan and Catanach](https://proceedings.mlr.press/v300/callahan26a.html)
motivate explicit stress tests for informative but misspecified designs.

Prioritize bounded Verus proofs of stale-epoch rejection, no double activation,
ancestry exclusion and cost monotonicity on the exact implementation or a
checked refinement. Existing rank and projection proofs have narrower scope.
Keep SQL crash tests, statistical validity and distributed authorization as
separate obligations. Each batch requires independent review, signed sources,
fresh BuildBuddy receipts, archived negative controls and an explicit
activation decision. P1–P4 can run offline while P0 is open.
