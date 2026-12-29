# Decision audit of the sealed eight-policy replay

## Scope and order of disclosure

This is a post-exposure diagnostic of the [signed replay](REPLAY.md).
The [primary loss and failures](RESULTS.md), all original protocols,
policies, deadlines and gates stand. Freeze this plan before computing
any permutation counts. No fitting, simulation, acquisition, new
provider call, test-family access, production path or additional panel.
The two cohorts have already informed the questions. This analysis
cannot be promoted to a confirmatory experiment.

Use the 100 development and 200 validation panels separately from the
[development](https://app.buildbuddy.io/invocation/4c539248-fd18-4263-a642-8882735e70e6)
and [validation](https://app.buildbuddy.io/invocation/1449f85b-3997-4d86-9fdf-d8211186a96a)
jobs at `6ba841007dafd247b57acbd54792ea35bf00dc83`, tree
`d4e17422b95c31d3fcf82e776d862c21d64d37d8`. Verify input digests,
ordered panel identity, all 32 policies and controls, pre-outcome
scores, refusal statuses and the Amarth and DoWhy contrasts before
interpreting the diagnostic. A discrepancy invalidates this audit.
Keep the eight information-use arms distinct from same-fact controls.

## Question and test

How frequently could an investigator have detected the simulated
effect in the correct direction from the returned table? This question
is separate from point estimation, linkage quality and causal identification.
Preserve the half threshold, abstentions, pre-outcome sign challenge,
all original scores and each 24-person outcome vector. Never change a
link or an abstention using an outcome.

For a supported table with k reconstructed positives, use the absolute
difference of means. Compute its two-sided tail over **all** subsets of
k of the 24 response positions, including equality and the observed
subset. Use the exact integer ratios of stored binary64 values, with
no rounding, Monte Carlo correction, randomization of ties or optional
stopping. Count a detection if and only if 20 times the tail count is
at most binomial(24, k). Use the observed signed difference for direction.
A refused table yields no test, no direction and no detection. Never assign
it a fabricated p-value. Keep null refusals in the null denominator and
non-null refusals in the power denominator. Also give conditional rates
with their support. Require independent recomputation of the individual
integer counts, statuses and signs.

Under the sharp null of zero effect on every person, outcomes in this
[generator](../allocation/generator.py) are independent and identically
distributed within a panel conditional on its configuration, and independent
of the pre-outcome grouping. Conditioning on the grouping and unordered
outcomes makes the permutation rank conservative with ties. This argument
requires that provider success has not selected outcomes. Check this
explicitly. It does not assert randomization of inferred identities or
validity under heterogeneous effects with a zero average. See
[Hemerik and Goeman](https://pmc.ncbi.nlm.nih.gov/articles/PMC6405018/)
and [Chung and Romano](https://arxiv.org/abs/1304.5939).
The grouping can lose all assignment information. A detection can then
be accidental even with a nonzero simulated effect. No individual finding
or mechanism is certified by this audit.

## Accounting and comparisons

Report all counts and denominators by cohort and five private profiles
as well as overall, separately for both signs of the alternative and
combined. Include null rejections, correct-direction and wrong-direction
rejections, supported non-rejections and each refusal. Give exact
equal-tailed 95% binomial intervals for the all-eligible rates. A sparse
or zero denominator cannot establish safety. Distinguish a wrong sign
among detections from the unconditional risk of such an error.

Use the same five paired comparisons as the replay, with the second
policy relative to the first in each pair.

1. Matched AGE to AGEL.
2. A to AGEL.
3. AGE to the challenged flat control.
4. AGEL to the challenged LI control.
5. Challenged flat to challenged LI.

Record discordant wins and losses and use two-sided exact binomial
tests on discordant pairs. Apply Holm jointly across the two cohorts,
five pairs and three events (correct detection on alternatives, wrong
detection on alternatives, null rejection), 30 comparisons, counting
no discordance as p = 1. More false or wrong rejections are worse.
For all three events also report the seven factorial effects with
the registered signs, using event indicators as success, 10,000 paired
environment bootstrap draws with seed 20261228 and inclusive 95% percentiles.
These intervals and profile breakdowns are descriptive. No aggregation of
the two cohorts, endpoint substitution, selection of a winning policy,
threshold tuning or deployment decision follows from these calculations.
