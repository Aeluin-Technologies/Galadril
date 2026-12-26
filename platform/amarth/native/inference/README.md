# Finite intervention profile

Use this crate only inside an admitted study. The host resolves the complete
study, projection, variable definitions, assumptions, law and sample revisions
in the issuer namespace. A handle cannot authenticate content. The graph must
be a complete hypothesis under the admitted premises. Dropping inaccessible
vertices from a more privileged model cannot establish causal sufficiency.

## Operations

1. Submit one static finite marginal intervention distribution over disjoint
   action and outcome axes to `identify`. The observational population is
   strictly positive and unselected. Require consistency and modularity.
   For DAGs assume independent disturbances. For ADMGs assume the unrestricted
   semi-Markovian class and no additional laws. The negative criterion only
   applies to that class and that distribution.
2. Call `verify` with the original target and proof. DAG replay reconstructs
   every retained parent set. Mixed replay checks directed ancestors after
   action removal, required districts, the scopes of each conditional division
   and either complete coverage or a blocked residual for a required district.
   Replay uses topological propagation and edge closure independently of the
   search traversal. The expression is closed by construction. See the
   [fixing rule](../../../../docs/science/amarth/Amarth-Identification.md).
3. Only a verified functional accepts a sample. Provide all axes in ascending
   key order with the last axis varying fastest. The dense plug-in procedure
   requires every sample cell positive. Its stricter empirical support check
   can refuse an identified target. It reports point probabilities without
   sampling intervals. It assumes population model compatibility and refuses
   numerical failure, including normalization error above 1e-9.
   For an intrinsic district D, let P be its external parents and E the
   remaining fixed coordinates. The population kernel is invariant in E.
   Empirical fixing can leave residual variation, so the estimator averages
   the fitted joint kernel over E with empirical weights p(E | P), summing
   out D before computing weights. Every response uses the same weights.
   For W → X → Y, intervening on X therefore pools across W by its observed
   proportions within X. Swapping the labels of W preserves the estimate
   up to floating-point rounding. This choice defines the finite-sample
   extension and makes no efficiency claim.
4. Keep separate the binary consistency bounds and fixed-stratum randomized
   intention-to-treat arithmetic. The latter requires a prespecified design,
   independent units, arm support and fixed population weights. It returns a
   Neyman standard error for the overall contrast and subgroup point effects.
   The frozen assignment rule has a point value only. Neither routine verifies
   randomization, learns a policy or authorizes an intervention.

Structural work is limited to 16 variables. For n variables and C dense cells,
evaluation uses O(C) numeric scratch and O(n C) work per conditional kernel.
The limits are 65536 cells and 8 million aggregate kernel cells. Reaching a
limit gives incomplete work. `estimate_while` checks cooperative cancellation
before sample processing, between divisions or factors, and before returning.
Stage results privately and fence any disclosure against revocation. These
in-process checks provide no service-level isolation or effect permit.

## Conditional interventions

For a nonempty same-world observation event use `identify_conditional`
and `verify_conditional`. The finite positive, single-law assumptions still
apply. The unrestricted model permits relabeling states. A negative result
concerns identification throughout this model, independent of any special
numerical law. Selected samples, additional experiments and restricted
structural equations require separate analyses.

The [IDC reduction](../../../../docs/science/amarth/Amarth-Identification.md)
exchanges each eligible observation for an action at the observed value.
Replay reconstructs the rule-two graph from the original edges and current
actions, uses D1 separation for every outcome, and checks that no exchange
remains before accepting the reduced joint certificate. Each pass allows
128 pair checks with at most 250000 search operations per pair, subject to
the graph's lower work bound. Exhaustion leaves the query incomplete.
The estimator restricts the joint to any remaining observation event and
checks the event mass before division. Missing sample support leaves the
structural certificate intact.

For A → M → Y with A ↔ M, let A equal a fair hidden bit. M copies either A
or the bit with probability 0.8, and Y copies M with probability 0.8 using
independent noise. Both models agree observationally. Setting A to one
changes the risk of M across models from 0.5 to 0.8. The joint intervention
is obstructed, yet the conditional risk of Y given M equal to one is 0.8
in both models. Rule two verifies that M can be exchanged for this target.

For A → Y, A ↔ Y and M ↔ Y, the test also witnesses a conditional
obstruction directly. Set A equal to a fair hidden bit U and let M be an
independent fair bit. The unrestricted model allows an unused M ↔ Y link.
Y copies either A or U with probability 0.8. The two models agree on all
eight strictly positive observational cells. Under do(A=1), M=1 has mass
10/20 in both models, but the conditional risks of Y=1 are 8/10 and 5/10.
These are exact population counts from enumerated noise assignments.

## Reproducible checks

Run `bazel test --config=remote //platform/amarth/native/inference:inference_test`
and build `:engineering_docs` with the same remote configuration. The test
oracle enumerates 512 disturbance assignments for each of 64 ordered three-node
mixed graphs. The 384 single-action queries give 325 identified risks compared
against direct intervention within 1e-12 and 59 obstruction replays. The count
is a regression vector. A single SCM per graph cannot prove nonidentification.
The same SCMs supply 768 conditional queries over both observation levels.
All 584 identified conditional risks match direct intervention and event
restriction within 1e-12. The remaining 184 have obstruction replays.
An independent binary completion oracle checks all 255 nonempty two-by-two
tables with counts from zero through three.

No selected populations, cross-world mediation, dynamic
policy learning, active experiment execution or external estimator adapter
is admitted. No benchmark or production qualification follows from these tests.
