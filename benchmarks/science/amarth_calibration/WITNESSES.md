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

## Randomized follow-up on an unresolved pair

Freeze this separate diagnostic at review b287f5f1 before opening streams
6–9. The original two planning windows use slope 0.6. They only select
the structural question. No fitted parameter, subject or outcome transfers.
Only the theoretical laws in cells 6 and 7 share the stated covariance.
This tests a preselected contrast on new populations. It does not validate
transport or stability between planning and confirmation.
Verify that only the chain versus fork review requests a mean contrast,
that neither proposal is dropped and that the observed-data search still
abstains. Preserve all earlier streams and output files unchanged.

Use the [equal-law example](../../../platform/amarth/INVESTIGATION.md)
as a population oracle. Verify the covariance matrices from the two
independent-noise factorizations and compare the two population effects.
In each fresh cohort randomize 64 independent units to each requested
level of X. Take independent standard normal U,V. Apply the following
fixed laws in stream order, with the same seed convention as above.

| Stream | Generating law | Mean difference | Interpretation |
|---|---|---|---|
| 6 | M = √2 U, Y = M + V | 0 | Fork, false challenge rate |
| 7 | M = X + U, Y = M + V | 1 | Observationally matched chain, power |
| 8 | M = X + U, Y = 0.1 M + V | 0.1 | Weak alternative, power |
| 9 | M = X + U, Y = M − X + V | 0 | Outside the pair, exact cancellation |

Use one two-sided SciPy equal-variance independent t-test per cohort,
appropriate for these i.i.d. Gaussian disturbances within treatment arms.
Record every raw p-value and estimated difference, the mean bias, rejection
counts at 0.05 and exact binomial intervals over 1,000 cohorts per law.
No pooled test or automatic promotion. The last stream tests sensitivity
to an omitted mechanism. Nonrejection cannot vindicate the fork even at
the population null. This design does not estimate CAnDOIT performance,
establish real-world feasibility, or compare the full Galadril stack.

## Retrospective sample size calculation

After observing the rejection rates in 185b1f2a, use the separate
`//benchmarks/science/amarth_calibration:power_test` diagnostic.
Only the two prespecified nonzero effects have a finite sample-size
question. Use the generating laws, never sample estimates. Under
assignment the two chain responses have within-arm variances 2 and
1.01, respectively. Their standardized contrasts are 1/√2 and 0.1/√1.01.
Use [statsmodels TTestIndPower](https://www.statsmodels.org/stable/generated/statsmodels.stats.power.TTestIndPower.power.html)
for equal-sized independent Gaussian groups at two-sided size 0.05.
Report power at 64 per arm, and bracket 80% by consecutive integer
group sizes. Zero mean change leaves only nominal rejection under
these laws, even with unlimited samples. This is a sensitivity
calculation, without a new holdout, external authorization, operational
cost model, or a recommendation to obtain these sample sizes.
