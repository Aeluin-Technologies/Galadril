# A two-environment diagnostic

This private profile compares one proposed continuous parent X and outcome Y
across two contexts E. No causal graph search, parent-set selection, ICP
confidence set or full JCI model is provided. KCI comes directly from
causal-learn 0.1.4.8. There is no Vision or ESKG path.

Only use independent complete units sampled under a declared design.
Require comparable measurements, common support, no outcome-based selection
and no direct intervention on the target. Each balanced cohort contains
64 to 128 units to bound the cost of dense kernel matrices. The numerical
range screen can refute overlap but cannot establish it in sparse regions.
All units need unique keys in one already authorized projection. Tenant and
projection values belong to the host. Their equality check cannot authenticate
them. No credentials or host identifiers go to the kernel test. Changes in
time or source identifier alone are insufficient to establish a new context.

Fix the input order Y, E, X. Use approximate KCI with empirical width and
no Gaussian process fit. Preserve three raw p-values. Reject individually at
0.05 / 3 for this single predeclared family. Error control depends on the
validity of the approximate p-values. Testing multiple proposed parents
requires a new multiplicity plan. A rejection of Y independent of E given X
challenges stability under these assumptions. It cannot name a hidden cause.
Non-rejection cannot establish invariance or transportability.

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
