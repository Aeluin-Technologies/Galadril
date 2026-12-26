# A single falsifiable contrast in a split-plot field trial

## Scope and freeze

Retrospective reproduction on public data. This protocol was specified after
checking the schema, site, factor levels and row counts, before inspecting
grain weights or computing effects. It is not a prospective registered trial.
Use the [1931 Rothamsted oats trial](https://kwstat.github.io/agridat/reference/yates.oats.html)
as transcribed by Kevin Wright in agridat. See also the
[randomization description](https://search.r-project.org/CRAN/refmans/dae/html/Oats.dat.html),
[Rothamsted report, p. 143](https://www.era.rothamsted.ac.uk/eradoc/article/ResReport1931-141-159)
and [Yates (1935), figure 2](https://doi.org/10.2307/2983638).

Freeze the [source bytes](https://raw.githubusercontent.com/kwstat/agridat/b29a5fa74ae44b96bca7388e4652084251728eda/data/yates.oats.txt)
at SHA-256 `b8947828cd4afcb99bd00baac290142f399fb8f13c9494953f042af813bfca83`.
The treatment variable is the recorded nitrogen program in cwt/acre.
Use `grain` in pounds per 1/80-acre subplot at harvest. The column
`yield` uses quarter pounds. Neither it nor straw enters the analysis.

## Question and hypotheses

How much did assigning 0.6 instead of 0 change mean grain weight in this
experiment? Code the comparison as 1 versus 0. Condition on variety allocation
and on the two subplots assigned to intermediate doses in each whole plot.
The estimand is the mean of the 36 remaining subplot effects, conditional on
this selection. Restrict conclusions to this field, season and three varieties.

- The candidate graph allows the whole plot to determine the assignment
  mechanism and affect grain, and allows assignment to affect grain. The
  design fixes the conditional probability of each extreme at one half.
  The graph encodes the design, with no claim of discovery or faithfulness.
- The rival sharp null specifies no change for **any** of the 36 subplots.
  Failure to reject it leaves the question open. A mean of zero permits
  nonzero effects that cancel and is a distinct hypothesis.
- Require correct recording, consistency, no interference, complete outcomes
  and independent uniform permutations of the four doses within whole plots.
  These assumptions come from the design, not an independence test. A
  conflicting allocation ledger or evidence of spillover invalidates the
  analysis. A fresh randomized season with separated plots could test
  transportability and spillover.

## Analysis and decision

1. Check all 72 unique physical locations and 6 blocks × 3 varieties × 4
   doses (0, 0.2, 0.4, 0.6). Reject omissions, duplicates, unknown levels,
   nonfinite measurements and revisions with mismatched source identity.
   Never impute or substitute another endpoint.
2. Identify by within-whole-plot exchangeability and positivity. Use DoWhy
   0.14 backdoor linear regression with categorical whole-plot indicators.
   Confirm that the adjustment set contains exactly the whole plot. In this
   balanced design the coefficient equals the equally weighted mean of 18
   paired differences, even under effect heterogeneity. Require agreement
   within 1e-9 lb with the direct paired contrast. Do not use ordinary
   row-wise p-values, bootstrap resampling or a pooled random-confounder test.
3. Use SciPy 1.18.1 [paired randomization](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.permutation_test.html)
   on the mean of the differences. Enumerate all 262,144 within-pair swaps.
   Reject the sharp null only at a two-sided p ≤ 0.05. This is the single
   primary test. Preserve the observed differences, p and denominator.
4. Separately report six block means, the leave-one-block-out means and
   a [95% t interval](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.ttest_1samp.html)
   on the six means (5 df). This sensitivity interval requires independent,
   identically distributed Gaussian block means. It is not design-exact.
   The direction is supported only when the sharp null is rejected, the
   interval excludes zero and every omission retains the same direction.
   Otherwise leave the direction indeterminate. Never infer all individual
   signs. Invalid inputs or numerical disagreements require abstention.
5. Differential controls include a balanced known additive effect, a sharp
   null, perturbations to pair membership and versions, and a conflicting
   direction. Never tune the analysis on the historical outcome.

Keep assessment, identification, estimation, sensitivity and currency
separate. Superseded evidence remains inspectable with its original digest.
No GOL authentication, identity resolution, operational publication, dose
recommendation or qualification of an entire maturity level follows from
this offline exercise.
