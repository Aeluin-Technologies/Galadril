# Challenging a structural implication on independent samples

Run `//benchmarks/science/amarth_calibration:witnesses` on BuildBuddy with
manual benchmark targets enabled and test-result caching disabled. Preserve
the worker record, the three exact parent and child pairs and the six rows
of raw p-values and exact 95% binomial intervals. This synthetic test uses local fixture keys within the
remote test. It exercises no GOL authorization or production publication.

The common candidate is X → M → Y. Each pair gets two Gaussian study windows
of 64 rows from streams 1 and 2. First plan the revision, then observe the
second window and replay that transition. The two windows do not contribute
to the subsequent tests. Freeze all three plans before the evaluation.
Refuse a missing or unexpected witness. Revision planning v2 preserves
both single-conditioner implications in the common-parent comparison.
The chain predicts independence of X and Y given M. The registered
experiment tests only the rival's implication M independent of Y given X.
The planner does not choose between these two tests. The other implication
has no p-value in this protocol and cannot increase the number of rejections.

| Rival | Implication tested | Test |
|---|---|---|
| X → M ← Y | X independent of Y | Two-sided SciPy Pearson test |
| M ← X → Y | M independent of Y given X | Two-sided statsmodels OLS test for M in Y on 1, X, M |
| X ← M → Y | No separating implication in this search | Abstain |

Observations are independent across rows with mutually independent
standard Gaussian disturbances. Set X = eX. For the collider use Y = eY
and M = X + Y + eM. Otherwise M = X + eM. The common-parent model has
Y = X + eY and the chain has Y = b M + eY.

Each cell contains 1,000 independent cohorts of 128 rows. Use NumPy
SeedSequence([6229051, stream]) with streams 0–2 for the collider and 3–5
for the common-parent model. Within a group evaluate the rival itself,
then the chain with b = 0.1 and b = 0.6. Reject only for p < 0.05. Each
cohort has one preselected test. The six rejection rates are separate
descriptive estimates of size or power. There is no pooled decision.
The output retains every raw p-value. Never choose a second test after
seeing the first result.

The initial instrumented run fixed the protocol before the samples and
observed 46, 196, 1000, 47, 209 and 1000 rejections in stream order.
Reusing those seeds is regression evidence. A faithful implementation can
have poor power. Failure to reject does not establish a causal direction,
nor does rejecting the implication identify the other model. The linear
Gaussian design cannot validate the method under dependent sampling,
nonlinear mechanisms, selection effects or adaptive multiple testing.
