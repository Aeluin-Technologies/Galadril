# Amarth architecture

Draft 1 · `amarth.study/1` · standalone logical contract for review.
This proposal extends [platform/amarth](../../../platform/amarth/README.md).
It grants no service capability, migration, effect or deployment. The
[shared scientific contract](../Contracts.md) (draft 2) governs Ref,
Definition, Time, Run, influence groups and release. A host must negotiate
the exact profile against a separately trusted minimum before opening
evidence. Retain the complete issuer including owner system, installation,
workspace and collection, and the full deployed Definition. Resolve the
revision head at the recording cut before selecting phenomenon time.
Preserve closed-end selectors as tagged points with explicit ownership.
Reject unknown versions, unavailable required capabilities, incompatible
units or unresolved references.

## Boundary and existing behavior

At Galadril revision `a2be7bb046064c86040136b83f96c89c55a11af2`,
Amarth is a Python package. Preserve public study, scenario, optimization,
decision and router calls. The proposed Rust core starts alongside them.
Native Gateway summaries already have consumers.

| Existing source | Compatibility rule |
| --- | --- |
| [Hypothesis](../../../platform/amarth/src/amarth/experiment.py) and [study](../../../platform/amarth/src/amarth/study.py) | Preserve explicit DAG validation, invalidated hypotheses, typed abstention and separation of search from assumed graphs. Lift only with an explicit vertex manifest, hidden timing, sampling and measurement declarations. Complete cases alone supply no selection design. |
| [PCMCI](../../../platform/amarth/src/amarth/discovery/pcmci.py) and [router](../../../platform/amarth/src/amarth/router.py) | Keep legacy strongest lag per pair, dropped self-history and corrected significance fields confined to that profile. Legacy DAG readiness is structural compatibility. Replay from admitted inputs for full lag tensors and test receipts. |
| [Structural study](../../../platform/amarth/src/amarth/structural.py), [DoWhy](../../../platform/amarth/src/amarth/estimation/dowhy.py) and [heterogeneous estimation](../../../platform/amarth/src/amarth/estimation/heterogeneous.py) | Retain conservative refusals. Block graph repair, substituted adjustment assumptions and preprocessing fitted outside training folds in verified runs. Recheck the executed functional. |
| [Vision runner](../../../platform/vision/src/galadril_vision/causal/runner.py) and [Gateway summary](../../../services/gateway/src/application/usecases/causal.rs) | Preserve permit, authorization, provenance, report shape and existing bounded summary checks. No conversion of legacy confidence or readiness flags into identification. Future readers require a separate version and fresh admission. |

## Native composition

D1 owns the sole Rust graph vocabulary and validators. D2–D5 depend on
that published crate by typed imports. No library-specific matrices, GOL
compiler internals, SQL handles, network clients or Python objects cross
the domain boundary. Domain types enforce invariants through fallible
constructors. Applications own ports for evidence access, test or fit
execution, cancellation, verification and private staging. Adapters decode
strict external records, convert units and implement those ports. A
standalone composition root supplies test doubles or isolated scientific
workers. Dependency tests reject reverse imports and evaluator linkage.

A Study binds scoped immutable revision, authorized input cut, unit and
eligibility, target population, sampling and dependence design, measurement
and inclusion definitions, valid and record times, measurement availability,
context, explicit variable map, optional identity draws, competing models,
assumptions, budgets and split manifest. Each operation has one tagged
[query](Amarth-Causal-Theory.md). A new candidate graph enters a separate
study revision. Require independent confirmation or valid selective
inference for estimation following discovery. A Run
additionally pins code, schema, method settings, solver and runtime,
thread limits, randomness and evidence generations. Canonical encoding
requires unambiguous typed keys, sorted unordered collections, preserved
ordered roles, explicit missingness, finite numbers and checked dimensions.
Reject duplicate keys and conflicting revisions before allocation of dense
workspaces. Raw protected bytes stay with the owner.

| Operation | Inputs and independent outputs |
| --- | --- |
| Discover | Admitted study and method return candidates and search diagnostics. Supplied hypotheses can bypass discovery. |
| Challenge | Held-out evidence, competing models and design yield discrepancies, refuters, possible latent explanations or proposed measurements. |
| Identify | Return a verified functional, witnessed obstruction, invalid request, unsupported case or incomplete work per [query and branch](Amarth-Identification.md). Attach separately verified bounds when available. |
| Estimate | Verified target and estimator binding plus admissible support and splits yield estimates with sampling uncertainty or abstention. |
| Simulate or predict | Declared executable model and regime, or predictive task and information cutoff, yield conditional simulation or prediction with named uncertainty. |
| Decide or design | Declared utility, feasibility constraints, evidence and risk rule yield a recommendation or experiment proposal. No effect port is granted. |

Each stage consumes immutable references and produces a tagged revision.
Record independently model feasibility, structural validation, identification,
sample support, numerical convergence, uncertainty and release disposition.
A supported formula may lack overlap. A parametric simulation may coexist
with a nonparametric obstruction. No point estimate on abstention. A
diagnostic records support, competing observations, necessary assumptions,
potential refuters and a feasible next measurement or why none was found.

Bind each external worker to an allowed method, exact artifact digest,
isolated storage and a typed request and response. Use bounded batches,
deadlines, cancellation, limited threads and explicit failures. Reject
misordered axes, graph mutations, invalid intervals and partial responses.
Only the application assembles the checked result. Retain the failed
attempt privately. Cancellation does not establish worker settlement.
Fence retries and ignore late completions for superseded generations.

## Identity and feedback

Let U=(Z,S) be the admitted identity partition and upstream states and
V=(G,θ) the causal structure and mechanism parameters, extending V with
causal hidden processes where declared. For admitted evidence O, partition
likelihood contributions into X and Y conditional on declared covariates.
Let q(u)=p(u|X), h(v|u)=p(v|u,X) and L(Y|u,v)=p(Y|u,v,X).
Here X and Y denote evidence views. Neither module may drop X without
separate conditional independence assumptions.
Count each observation occurrence once. Overlap requires an explicit
shared measurement law. For the common semi-modular profile use

$$
m_\eta(u)=\int h(v'|u)L(Y|u,v')^\eta\,dv',\qquad
\pi_\eta(u,v)=\frac{q(u)m_\eta(u)}{\int q(w)m_\eta(w)dw}
          \frac{h(v|u)L(Y|u,v)}{m_1(u)}.
$$

Set m₀=1. Require finite positive normalizers on necessary support. An
incompatible draw is a model conflict. Default cut mode freezes coherent
weighted draws and propagates each through its own cohort and analysis.
Report incompatible targets, unresolved mass and within- and between-draw
variation. Never manufacture a graph from majority edges. Pairwise identity
scores cannot replace partition draws. Semi-modular mode requires 0<η<1,
an auxiliary model, sensitivity grid, independent tuning and a feedback
permit. Joint mode at η=1 requires a reviewed common generative law, solver
and coupled receipt. Both remain disabled without qualification. Derived
effect labels cannot confirm their own identity inputs under a new ID.

## Invalidation and authorization

Record input-to-consumer postings with site and group. Ordered AND
premises and alternative OR groups apply only to logical justifications.
Logical support alternatives, probabilistic factors, causal mechanisms,
associative retrieval, provenance and execution are distinct edge kinds.
Logical recursion requires a supported least fixed point. Solver and
causal cycles need their own semantics. Provenance remains well founded
and execution dependencies must be schedulable. Include absent matches,
rejected hypotheses, candidate order, masks, calibration, selectors and
model training lineage. Every derived artifact inherits all source and
control obligations through GOL IFC.

On insert, correction, split, deletion or revocation, walk reverse postings
and both old and new selector memberships. Stage one atomic successor
change set against the expected cut, using authenticated causally closed vectors across
services. Bound propagation to a fixed point of outputs and obligations
excluding fresh receipt IDs and clocks. Refuse unresolved results.
Invalidation cannot schedule an effect. A changed row can alter every
separator and adjusted test. Recompute the full affected search unless a smaller region is proved.
A training edit invalidates every prediction from that fit. Reuse an
unaffected symbolic derivation only after checking the exact premises,
bindings and current authority. Compare current computational results
to a clean run and history, custody and permissible release to independent
replay of the same operations. Publish coherent revisions, reverse
postings and invalidations atomically or via a replayable commit record.
Reject key reuse with a different digest. Reconcile lost acknowledgements
with the owner before retry. Restore only complete admitted checkpoints.

For fixed query, configuration and random tape, equal authorized projection
histories must produce identical visible transcripts. Gate before candidate
formation, joins, sampling, preprocessing, training, scheduling and reuse.
Do not project confidential paths through a privileged graph. Do not infer
sufficiency from the absence of authorized confounders. Couple seeds by
visible keys and stage. Isolate caches, workspaces, ledgers and learned
state by tenant, principal, purpose and effective cut. A cache entry
conveys no permission. Preserve PostgreSQL RLS, SpiceDB, applicable Cedar,
Gateway permits, GOL IFC and transitive provenance.

Recheck live authority on restore, transfer and publication. Order each
release, including stream chunks, with all relevant revocations. If a
fence cannot cover an authority, refuse the strong profile. Discard new
outputs after a winning revocation. Keep private audit details, times,
counts, global IDs and cache status outside the visible transcript. Test
hidden changes, stale resumes and both race orders. Shared contention,
timing channels and cancellation isolation need separate evidence. A
library test alone cannot establish deployed non-interference.
