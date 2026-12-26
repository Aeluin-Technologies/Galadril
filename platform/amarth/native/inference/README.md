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

## Reproducible checks

Run `bazel test --config=remote //platform/amarth/native/inference:inference_test`
and build `:engineering_docs` with the same remote configuration. The test
oracle enumerates 512 disturbance assignments for each of 64 ordered three-node
mixed graphs. The 384 single-action queries give 325 identified risks compared
against direct intervention within 1e-12 and 59 obstruction replays. The count
is a regression vector. A single SCM per graph cannot prove nonidentification.
An independent binary completion oracle checks all 255 nonempty two-by-two
tables with counts from zero through three.

No conditional IDC, selected populations, cross-world mediation, dynamic
policy learning, active experiment execution or external estimator adapter
is admitted. No benchmark or production qualification follows from these tests.
