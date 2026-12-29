# Split registers, paired development experiment

This is a development study under the [split allocation design](../../../docs/src/science/amarth/split-allocation.md).
It compares A and AL on identical information. It cannot establish the effect
of G or E, transportability, release authority or the joint eight-arm contrast.
Keep the first sample, all adverse results and the direct DoWhy controls.
Do not use these streams for tuning or future holdout claims.

## Fixed design before observing results

Use HMAC-SHA256 with four-byte big-endian length framing and independent
stream names under the public development key `split-registers-development-v1`.
Generate 100 independent environments with 24 disjoint two-entrant bookings
in each of two profiles. Each booking contains one index intake and a single
receipt. The independent fair allocation coin selects the index or the other
entrant for treatment. There is no cross-booking identity, interference,
nonadherence, missing receipt or outcome-dependent enrollment. The index is
always followed. Compare source descriptors only within that booking.
Randomize order and opaque identifiers. No outcome, true label or scenario
metadata may enter scoring, LI, tie-breaking or choice of observations.

Generate three independent uniform categorical fields with alphabet sizes
8, 16 and 32. For each receipt field independently copy the recipient value
or redraw uniformly with probability 0.20 in development and stable use.
Use 0.65 in the damaged-source stress. Include accidental agreements.
Use scikit-learn LogisticRegression with fixed defaults on the three equality
bits and a balanced independent development panel of 8192 pairs. Freeze the
model for all evaluation. Preserve coefficients, training and comparison
pins. A score is conditional model output. Calibration is unassessed.
This supervised baseline is for measuring the LI channel against a matched
flat scorer. It does not qualify Splink or any production linker.

For each booking solve the full two-record population with LI's MicroEp
prior (lambda 0.5 and discount zero). This yields equal prior odds at
size two. The sole observed score contributes its natural log odds once.
Under this fixed model the exact probability of a shared label is the
input score. The flat control is consequently strong. No improvement is
guaranteed. The externally fixed training artifact is shared evidence.
Condition on it, do not claim independent estimation of its parameters.
Use independent solver seeds, two chains, 32 discarded sweeps and 64 draws
per chain. Preserve every ordered partition and the entire authenticated
exchange. Require a live synthetic Cedar and GOL grant in the private worker.
Record the LI pin, ordered roots and original model for each booking.

Compare two equal-cost error decisions, linking strictly above 1/2 and
separating strictly below. A uses the original score and AL uses the
frequency of within-draw label equality. Refuse ties in either arm. Any
unresolved unit or lack of overlap precludes that environment's estimate.
No link is materialized. Keep draws separate, never fit on partial cohorts,
and do not average effects across draws. This comparison measures a
conditional hard decision and the cost of Monte Carlo uncertainty.

For independent standard Gaussian P, Q and errors draw M = P + Q + eM,
R = M + eR and Y(t) = R/4 + eY + t. Use the same unit disturbance at both
potential assignments. Withhold P, Q, M, R and both potential outcomes from
linkage. The working graph assumes allocation → response. Each arm gets
one Amarth DoWhy call and an independent direct DoWhy call on its own
complete linked table. Check empty adjustment and the difference in means
at 1e-9 absolute tolerance. The oracle-linked contrast is a grading control.
The conditional fit cannot identify a marginal effect under uncertain links.

Score every booking, including ties, with full candidate coverage by design.
Report precision, recall, false merges, refusals and disagreement with the
exact two-state control. Within each profile report all 100 environments,
conditional bias and RMSE, plus capped squared loss at unit scale with
loss one for every missing answer. Report mean loss(A) − loss(AL) with
10,000 paired environment bootstrap draws. Do not select successful pairs.
Preserve the observed and control data, costs and independent replay pins.
A host failure is a failed experiment. No retry may replace an observation.
A single networkless BuildBuddy action shares the fixed data and provider
budgets. Report component costs separately. This does not isolate worker
performance or prove budget parity across separate deployments.

Transmit the score by exact binary64 bits and check its reconstruction
before grading. Keep 2,400 bookings per profile. Count every true link
in the recall denominator, every positive decision in precision and
every negative case in the false-merge rate. Report ties separately.
Require at least one unit per group for the linear contrast. A singleton
does not validate uncertainty quantification. Report degenerate intervals
as descriptive only. Distinguish the unit effect of 1, the realized
oracle-linked difference and the two reconstructed differences. Only
the initial coin is randomized. The provider assumptions are conditional
on each reconstruction, with no transfer of the randomization guarantee.

## Later analyses on exposed triads

The [support comparison](SUPPORT_RESULTS.md) found no overall gain in
true assignment coverage from ranking a fixed number of tables by model
mass. The [history diagnostic](HISTORY_RESULTS.md) reduced Brier loss
under direct damage and raised false merges. Neither result qualifies
automatic linkage. Both retain the [original evidence](CHECK_RESULTS.md).
