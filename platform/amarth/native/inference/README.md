# Finite intervention profile

This test-only crate replays admitted study fixtures. The host resolves the complete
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
   [fixing rule](https://github.com/Aeluin-Technologies/Galadril/blob/be07d8e0f871ea0895fe573a9b9db056e319d314/docs/science/amarth/Amarth-Identification.md).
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

The [IDC reduction](https://github.com/Aeluin-Technologies/Galadril/blob/be07d8e0f871ea0895fe573a9b9db056e319d314/docs/science/amarth/Amarth-Identification.md)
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

## Fixed-target intervention intervals

`standardize` accepts two verified DAG functionals with the same graph,
sample, premises and single binary outcome. Their only action sets the same
binary treatment to zero and one respectively. The exact treatment parents
W block every back-door path at its first noncollider and precede treatment.
The outcome cannot itself be a parent. The host must authenticate a separate
`IndependentTarget` declaration binding the target masses, sampling units,
eligibility, independent ascertainment, exchangeability, consistency,
no interference, target transport of both arm risks and prespecified support
limits. The calculation uses no fit or adaptive selection. The summary and
its cell counts are private diagnostics. They grant no authority and cannot
replace proof replay.

The target weights w are fixed before sampling. The estimator sums each
stratum risk times its target weight. Each unit in arm a, stratum j has
weight wⱼ/nₐⱼ. For both arm risks and their difference, let S be the sum of
squared unit weights, adding both arms for the difference. Conditional on
the allocation and parent strata, independent binary responses give the
two-sided Hoeffding tail bound 2 exp(−2r²/S). With radius √(2.4 S), the
union bound for the three estimates is 6 exp(−4.8) < 0.05. Intersect the
interval with the parameter range. Standard errors separately use the
sum of wⱼ² p̂ₐⱼ(1−p̂ₐⱼ)/(nₐⱼ−1). An observed constant response can have a
zero estimated standard error while its confidence interval retains width.

Refuse missing parents, missing target mass, unsupported designs, and any
stratum below either the declared independent arm count or observed arm
share. The latter is a diagnostic and cannot establish population positivity.
These checks use treatment and baseline counts only. Zero successes are
valid observations for this binary mean estimator. The original full joint
plug-in evaluator continues to reject zero cells. No interval here covers
clustering, estimated target weights, data-dependent selection, other queries
or structural uncertainty.

### Exact coverage and local timing

`interval_tests::exact_conditional_joint_coverage_includes_constant_observed_arms`
enumerates 9⁴ possible response totals with eight independent observations
in each of four arm-stratum cells. Integer binomial weights sum to 4³² for
each design. The two target strata have masses 3 and 1. Risks below are in
control-stratum order followed by treatment-stratum order. Bias was below
1e−12 in magnitude. All allocations met the prespecified support checks.

| Arm risks | Joint coverage | Difference RMSE | Mean difference interval width |
| --- | ---: | ---: | ---: |
| .25, .75, .75, .25 | 99.822% | .17116 | 1.20584 |
| .50, .50, .50, .50 | 99.660% | .19764 | 1.22129 |
| .75, .75, .25, .25 | 99.808% | .17116 | 1.08436 |

These intervals are conservative. A separate oracle checks all 121 pairs
of arm counts from zero through ten against a minimum of two per arm and a
25% minimum share. There is no extrapolation or trimming.

Direct optimized Rust 1.99.0 on an Apple M2, macOS arm64, one test thread,
one synthetic study. Run `interval_tests::dense_intervention_profile_cost_and_shape`
with `--nocapture --test-threads=1`. Every binary axis other than treatment
and response is a treatment parent. All cells contain 25 independent units
and target masses are uniform. The clock includes grouping, intervals,
shape and null-effect checks and report drop. Graph proof construction and
host authorization are outside the measurement. First is the first call per
shape. Subsequent calls reuse the immutable sample. Values are microseconds.

| Cells | Repetitions | First | p50 | p95 | p99 | Reports/s |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 8 | 2000 | 4.375 | .458 | 1.042 | 1.875 | 1490603 |
| 4096 | 128 | 73.208 | 78.167 | 246.500 | 335.083 | 9964 |
| 65536 | 32 | 1528.250 | 1544.625 | 2120.583 | 2422.625 | 600 |

Across all shapes, macOS `time -l` measured 0.07 s elapsed, 0.06 s user,
0.00 s system and 3,489,792 bytes maximum resident size for the test process.
These short measurements characterize this implementation. They provide no
service latency guarantee or evidence about shared workloads.

## Reproducible checks

Run `//platform/amarth/native/inference:inference_test` and build
`:engineering_docs` on a BuildBuddy runner. The test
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

## Conditional event projection

Run Verus on the remote Linux runner with the pinned GOL toolchain using
`verus --crate-type=lib platform/amarth/native/inference/src/conditional/projection.rs`
from the repository root. The Rust normalizer calls the same predicate.
For a joint of shape (k, w, s) and level v, the proof obligations cover
exact selection of k·s rows, without duplicates and in canonical order.
Only the proof uses the inverse map. The executable predicate uses division
and remainder by positive integers, with no index multiplication.

The caller supplies the positive stride and width, valid level, checked
shape and canonical ordering. Iteration, simultaneous filtering on multiple
axes, floating-point normalization, identification and the GOL receipt remain
outside the proof. The mixed-axis regression in `//platform/amarth/native/inference:inference_test`
checks all six events in a 2×3×2×2 joint after conditional replay.
