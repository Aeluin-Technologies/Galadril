# Can shared measurement uncertainty explain the linkage errors?

## Status and scope

This is a post-disclosure diagnostic at signed assembly
`56190f3afbfd0ead650f9aa6b7cd03457db358a0`, specified before computing
the new scores. It changes no [pilot](PROTOCOL.md), [validation](VALIDATION.md),
[replication](REPLICATION.md) or [six-check](audits/README.md) decision.
Those studies have already disclosed outcomes. No prospective evidence,
new label, acquisition, donor experiment or release authorization follows.
All code is test-only. Never route a case or update a ledger from it.

The [replication](DECISION_RESULTS.md) found 235 true links among 2,346
reviewed LI scores below .1. The input model trained with independent
.20 redraw. It interprets a discrepancy as considerable evidence against
equality even when the source has lost almost all information. We ask
whether changing measurement assumptions, sharing evidence across a panel
or integrating over assignments is responsible for a change in scores,
calibration or supported contrasts.

Use only the original 100 development panels, the first 200 validation
panels and the separate 200 replication panels, in that order within each
series, without pooling or replacement. Regenerate the pre-outcome inputs
from the published commitments. Verify the precise original model surfaces,
ordered projections, LI evidence and binary transfer digests against the
previous BuildBuddy outputs before processing them. Pin responses and
the grading truth separately. Do not execute the old statistical releases
again. Synthetic control flow on a shared test VM is the trust boundary.

## One measurement model, controlled comparisons

Use the original A, AG, AE, AGE and challenge rosters without changing any
role or selection. For each, compare the following six computations.

| Suffix | Frozen input and role |
|---|---|
| hgb | Original flat prediction on all nine bits |
| draws | Original LI ownership frequency in all 128 five-state draws |
| exact | Sum of the two exact LI masses assigning the benefit to the index |
| fixed | Replace fitted odds by the training measurement law at q = .8 |
| independent | Integrate a uniform q separately per booking, shared by its edges |
| shared | Integrate one uniform q jointly over the 24 bookings |

Treat the AGE sequence as the main diagnostic. A and AE knowingly risk
misaligned fields. The challenge chooses a source on the same agreement
observations. Its selected roster does not carry the full selection
likelihood. Report it as a sensitivity analysis. Never pool the two
sources as independent readings. No scoring method may inspect responses,
historical truth beyond the frozen choice, profile, assignments or checks.

For a field of alphabet size K = 8, 16 or 32 use nonmatch agreement
u = 1/K and match agreement m = u + (1 − u)q. This uses the known
alphabet and uniform independent categories as model assumptions.
The shared degree of reliability q is unknown. q = 0 represents complete
redraw. A continuous uniform prior places zero mass on exact redraw.
Under unit slips the true match agreement for partial damage is independent
of K, so the common-q law is misspecified there. Neither uniform categories,
common damage across fields nor conditional independence is assured on
other registers.

For a match edge use m/u for an agreement and (1 − m)/(1 − u) for
a disagreement. Multiply the three field ratios. For each state, multiply
the verified synthetic working mass by the new-to-old
ratio of edge likelihood ratios, only for edges joined in that state.
Never multiply the new evidence by the old likelihood twice. Verify parity
against the direct five-state calculation with prior weights 2,1,1,1,1.
The latter is an intentionally strong mathematically equivalent comparator.
Changing a likelihood gives a new hypothesis, never a new LI receipt.

Let D_i(q) be the total corrected mass and N_i(q) its ownership part.
Conditionally on q, p_i(q) = N_i(q)/D_i(q). The shared mixing density
is proportional to the product of all 24 totals. Independent averaging
uses the ratio of the two individual integrals. The total likelihood
has degree at most 216. A conditional probability times the corresponding
weight cancels its own denominator. The 109-node [Gauss–Legendre
rule](https://dlmf.nist.gov/3.5#v) is exact through degree 217 in exact
arithmetic. Cross-check floating arithmetic independently. Treat any
failed receipt, altered evidence, missing booking, nonfinite value or
numerical disagreement beyond 1e-10 as a failed diagnostic.

## Keep the decisions and uncertainty distinct

Retain the original .5 threshold and tie abstention for every hard roster.
Keep every no-overlap, abstention and error in unit-capped squared loss.
Use the same Amarth and direct DoWhy fit per supported hard roster,
the same empty adjustment and the same supplied graph. Physically rotate
three groups of ten selectors. Every selector receives the same sealed
packet. Charge the full shared computation to each selector. Keep original
per-selector caps, thread count, 1,800 second linkage deadline, eight CPUs
and 32 GiB action request. Record observations, scores, decisions, checks,
costs and refusals. Any budget breach or failure of a previous control
invalidates a comparison. No standalone cost claim.

Report the two adjacent comparisons from the original pipeline (HGB
versus sampled, sampled versus exact), then exact to fixed, fixed to
independent and independent to shared. Also report shared versus exact
and HGB. Cross the original three factors using the original HGB reference
and the alternate LI-side scores. Report panel-paired changes in Brier,
ten-bin calibration, false and missed links, tie counts, all-panel loss,
conditional bias and RMSE, correct-direction detections and false
rejections from the [exact decision audit](DECISIONS.md). Retain per-profile
breakdowns. Use descriptive paired percentile intervals with 10,000
resamples and seed 20261228. Do not pick a winning policy from these results.

For AGE and challenge only, separately compute Amarth sensitivity to the
entire latent assignment distribution. Compare the original exact working
law, the corrected shared mixture and the product of its one-booking
marginals. The last comparison changes only cross-booking dependence.
Keep the probability that a contrast has no support. Report the mean
and variance of the difference of means conditional on nonempty groups
with full multiplicity, using a count and moment recurrence. These are
moments under a pre-outcome working model. The law never conditions on Y.
Do not score the mean as a new estimator of the true causal effect or
call its dispersion a sampling interval. A small support loss alone cannot
establish identifiability. In the complete redraw control, assignments
are independent of measurements. Confident scores or lucky contrasts
there do not evidence informative linkage.

[Bayesian matching](https://arxiv.org/abs/1601.06630) motivates keeping
dependence constraints. The [joint causal linkage literature](https://arxiv.org/abs/2002.09119)
also models relationships with outcomes. We keep the original information
cut so that downstream responses cannot confirm identity. Neither paper
validates this particular working law or the assignment sensitivity measure.
