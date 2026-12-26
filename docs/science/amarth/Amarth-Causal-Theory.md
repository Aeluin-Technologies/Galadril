# Amarth causal theory

This specification extends [Amarth](../../../platform/amarth/README.md) under
the [shared scientific contracts](../Contracts.md). It defines conditions
for accepting a result. It does not assert that a backend meets them.
At baseline a2be7bb04, [investigate](../../../platform/amarth/src/amarth/study.py)
keeps discovery separate from assumed DAGs and abstains on identification
without one. Preserve that behavior for legacy calls. Lift a
[Hypothesis](../../../platform/amarth/src/amarth/experiment.py) only with
explicit domains, latent timing, sampling and model assumptions. Preserve
invalidations. The old grid digest alone cannot identify a study.

## Study and question

Freeze these records before seeing confirmation outcomes. Each referenced
object carries the scoped revision and security obligations of the shared
contract. Unknown premises remain explicit.

| Record | Required semantics |
| --- | --- |
| Design | Eligibility at time zero, assignment versus receipt, versions and comparators, follow-up, units of assignment, sampling and analysis, dependence clusters, interference or exposure map, target population and weights |
| Observation law | Regime and intervention targets, available joint measurements, units and transformations, sampling frame, selection event, censoring and missingness indicators, measurement error, cadence, event and record cuts, availability at decision time |
| Model class | Variable dictionary including isolates, structural family and allowed completions, hidden states and exogenous dependence, permitted mechanism changes, parameter and support restrictions, domain of solvable interventions |
| Query | One tagged operation, ordered inputs and outcomes, conditioning event, horizon, functional, reference population and scale, information available under each action, required precision and uncertainty interpretation |
| Premise | Proposition, owner, scope, revision, rationale, evidence for and against, status, testable consequences, sensitivity range and invalidation triggers |
| Run | Design through premise revisions, authorized manifest, algorithm and adapter pins, identity draws, partitions, random tape, resource ceiling, receipts and supersession links |

Reject aliased units, impossible timing, overlapping contradictory actions,
ambiguous versions and incompatible domains. Separate declared assumptions,
checked design properties, empirical challenges, contradictions and unknowns.
An unresolved required premise blocks the claimed profile. A hypothetical
branch can explicitly assume it and must display that condition. A
contradiction closes the branch pending revision. Failure to reject a
statistical null cannot discharge an assumption.

| Operation | Question and admissible answer |
| --- | --- |
| Discovery | Which structures fit a family and evidence? Return candidates, unresolved marks, search limits and alternatives. |
| Identification | Which population functional or set is implied by available laws and assumptions? Return a derivation, exact obstruction, bounds or abstention. |
| Estimation | What does a sample imply about that functional? Return estimates, design-specific uncertainty and diagnostics. |
| Prediction | What future measurement is likely given available history? State the observational regime and validation loss. |
| Simulation | What would a specified model generate under an intervention or shared factual noise? State model dependence and simulation error. |
| Decision | Which feasible action optimizes an explicit objective under specified uncertainty? Return a proposal, constraints, risk and alternatives. |

These tags constrain consumers. A ranked candidate, q-value, DAG fit flag,
high forecast accuracy or policy score cannot be cast to an identified
effect. A newly proposed graph enters a separate study revision. Estimation
after graph search needs independent confirmation or valid selective
inference and still conditions on structural assumptions.

## Structural semantics

An acyclic structural causal model consists of endogenous variables V,
exogenous variables U with joint law P(U), and measurable assignments
\(V_i=f_i(Pa_i,U_i)\). In topological order every node's inputs are
available, so induction gives a unique realization for each U. Hard
intervention replaces only target equations by constants. A stochastic
policy replaces them by normalized kernels on permitted past information
with specified randomization independent of future shocks. Verify order
again. Modular invariance of all other equations and the exogenous law is
an assumption. Independent disturbances give the observed DAG factorization
when all nodes are measured. With dependent errors represent their structure
explicitly. Markov factorization alone does not grant faithfulness or
identify direction.

For a fixed unit let \(Y(a)\) be its outcome under the declared version of
action a. Consistency requires \(Y=Y(A)\). Specify absence of interference
or index the outcome by a joint assignment, with a justified reduction
to an exposure mapping. Shared contacts can affect both the potential
outcome and the sampling variance. Duplicating a unit in relational rows
changes neither the number randomized nor the number independently sampled.
Require a grounded intervention and specified spillover horizon before
interpreting a relational dependence causally.

For binary A, ATE averages \(Y(1)-Y(0)\) over the target, ATT over the
treated and CATE over strata of baseline modifiers. These are different
questions even on the same table. Random assignment can justify exchangeability
of assignment. Nonadherence, attrition and interference require their own
analysis. Follow [Rubin](https://dash.harvard.edu/entities/publication/73120378-82c0-6bd4-e053-0100007fdf3b)
and [Hernán and Robins](https://www.hsph.harvard.edu/miguel-hernan/wp-content/uploads/sites/1268/2024/04/hernanrobins_WhatIf_26apr24.pdf)
for the potential-outcome and longitudinal designs.

A population simulation draws fresh U. A factual counterfactual conditions
U on the factual evidence under the original model, replaces assignments
and predicts with that same U. Integrate over compatible noise when inversion
is ambiguous. Reject impossible evidence and unsupported couplings. In a
randomized trial with fair binary U, compare paired responses (U,U) and
(U,1−U). Both arms have identical fair marginals and ATE zero in both
models. The chance of individual benefit is zero versus one half. Even
the two intervention laws leave this pairing unresolved. Distinguish
[structural counterfactual identification](https://jmlr.org/papers/v9/shpitser08a.html)
from fitting an invertible noise model.

Unroll delayed equations on an explicit horizon with initial history,
within-tick order, clock uncertainty, shock dependence and regime changes.
Never fold lagged recurrence into simultaneous feedback. For simultaneous
equations require existence, uniqueness, measurability and intervention
closure or a separately specified solution-selection law. For example a
linear block x = Bx + b with a certified induced infinity norm below one
has a unique fixed point by contraction. Every principal subblock retains
the bound when some coordinates are fixed. Check stochastic replacements
separately. The cycle x=y, y=x fails uniqueness. Even a solvable cycle
cannot enter the acyclic identification procedure.

## Boundaries and replay

Use the shared cut by default. LI-ESKG supplies coherent weighted draws
of assignments and states. Condition the study on each draw. Bind any
shared state once, distinguishing it from a new hypothesized causal factor.
A new identity can change time alignment, cluster membership and even
eligibility. Preserve incompatible mass and require comparable targets
before pooling. Semi-modular influence needs an approved power, auxiliary
likelihood, unique evidence accounting and sensitivity runs. Joint inference
needs one checked generative model and solver. Both follow the normalization
in the shared contract. Reject an inferred effect reintroduced as independent
identity evidence through any derived label, feature or replay.

Authorization precedes even design-dependent candidate selection, splitting,
aggregation, mask construction and random ordering. Use only a permitted
projection with approved training lineage. Recheck live authority at reuse,
resume and fenced release, including discarded alternatives. Preserve host
RLS, SpiceDB, applicable Cedar, Gateway permits and GOL IFC. For equal
authorized histories, fixed request, configuration and keyed random tape,
each deterministic stage sees equal inputs and produces equal outputs by
induction. Verify this obligation on actual transcripts including refusals.
Test protected link changes, foreign tenant load, hidden outliers and
revocation during fitting. Deny stale release and compare restart with
cold authorized replay. Treat timing and resource isolation separately.

Record logical, probabilistic, causal, associative, provenance and execution
edges separately. A corrected occurrence or new matching row invalidates
dependent selectors, folds, model choices, certificates and releases.
A causal cycle gives no execution order. With indexed postings, marking
affected nodes and edges takes O(vertices + edges) in the visited dependency
region, excluding selector resolution and recomputation. An unproved local
update requires full affected replay. Charge every graph and identity
branch, including abstentions. Test branch reordering, a first match to an
empty selector and retraction of a shared calibration against full replay.

## Cross-review decisions

The [architecture](Amarth-Architecture.md) owns the study envelope.
This document constrains each requested operation to one tagged question.
Challenge uses the [latent-factor discrepancy](Amarth-Latent-Factors.md)
without requiring a latent candidate. The [graph model](Amarth-Graph-Model.md)
owns endpoint validity and simultaneous solution witnesses. A completed
[discovery](Amarth-Discovery.md) search can still leave graph ambiguity.
Only a separate [identification](Amarth-Identification.md) receipt can
admit a functional for [estimation](Amarth-Estimation.md). Preserve every
refusal in the [evaluation](Amarth-Evaluation.md) ledger.

Under shared draft 2, using its local notation, both downstream factors
condition on X. Write h(v given u) for p(v given u,X) and L(Y given u,v)
for p(Y given u,v,X). Dropping X needs separate conditional independence.
The cut does not remove this dependence. Test the shared finite example
and perturb Y alone. Require identical cut weights and preserve any
conflict. Compare paired raw histories through admission including full
foreign queues. Compare current computation with a cold run and custody
with replay of the same operations. A revoked historical alternative can
block reuse even if a fresh study can proceed.
