# A two-environment diagnostic

This private profile compares one proposed continuous parent X and outcome Y
across two contexts E. No causal graph search, parent-set selection, ICP
confidence set or full JCI model is provided. KCI comes directly from
causal-learn 0.1.4.8. There is no Vision or ESKG path.

## Admission and replay

Use two balanced cohorts of 64 to 128 complete independent units each.
Require comparable measurements, common support, no outcome-based selection
and no direct intervention on the target. Each row has a stable record key
and a host-resolved sampling cluster, both pseudonymous and unique across
the projection. Treat a repeated subject or jointly sampled group as one
cluster. This profile refuses multiple rows from the same cluster. It cannot
discover undisclosed grouping or resolve aliases from the numerical values.

Parent and outcome measurements are finite IEEE 754 binary64 values. The
adapter accepts integer inputs only when conversion is exact. Decimal
fractions supplied as floating-point JSON numbers already have binary64
semantics at decoding. The host must preserve the original measurement
precision and units in its projection and decline incompatible sources.

Each context must carry an assignment record and an explicit exogeneity
declaration. A new source or time window alone is insufficient. Refuse an
unknown assignment, a regime inferred from these data or a policy responding
to the outcome. KCI cannot establish exogeneity. Historical inputs without
these declarations need the original sampling design before replay.

The common parent range is the intersection of the observed X ranges.
Record the number of rows in this closed range for each cohort. Refuse
a nonpositive range width or a zero count, including a central sample
inside a hole in the other sample. This bounded empirical check can miss
other support gaps and cannot establish population overlap. Both full
cohorts enter the test without trimming.

Before comparison or replay the host must authorize the entire projection.
The binding references its tenant and immutable selection. The private
`causal-learn.0.1.4.8.kci.yex.v1` archive commits to the validated input in
order, including the comparison design, binding, assignment, unit and
cluster keys, and measurements. Only the numerical matrix goes to KCI.
Keep the digest and diagnostics under the source access policy.
`verify` recomputes the three tests from independently supplied inputs and
requires byte equality with the archived result. Changing only a key still
invalidates replay. Numerical drift requires investigation even if the
decision is unchanged. The digest confers no authority or authenticity.

## Statistical interpretation

Fix the input order Y, E, X. Use approximate KCI with empirical width and
no Gaussian process fit. Preserve three raw p-values. Reject individually at
0.05 / 3 for this single predeclared family. Error control depends on the
validity of the approximate p-values. Testing multiple proposed parents
requires a new multiplicity plan. A rejection of Y independent of E given X
challenges stability under these assumptions. It cannot name a hidden cause.
The conditional status is `challenged` on rejection and `indeterminate`
otherwise. Non-rejection cannot establish invariance or transportability.
The three-test family excludes repeated exploration across other cohorts,
predictors or adaptively chosen regimes.

## Reproduction

Run `//platform/amarth/tests:test_environments` on BuildBuddy. Compare all
nine values with direct calls to the pinned provider on separately assembled
matrices. Each environment has 96 Gaussian units with standard deviation 1
for X and 0.4 for residual noise. The first slope is 2. Seeds are 42 and 43.

| Second environment | p(X,E) | p(Y,E) | p(Y,E given X) |
|---|---:|---:|---:|
| Unchanged | 0.082114 | 0.024867 | 0.197944 |
| Mean of X raised by 0.9 | 4.973e-6 | 1.052e-5 | 0.043731 |
| Slope changed to −2 | 0.082114 | 0.103198 | 1.197e-7 |

One seed pair checks behavior and adapter fidelity only. Further replication
and independent calibration are required for use in scientific decisions.
