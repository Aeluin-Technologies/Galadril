# From discharge to active structural review

This is a new, disabled development experiment on top of 577c9ceea. Preserve
[the earlier topology study](BAVARIA.md) and its negative findings. Its
network was seen. This is neither a fresh geographic holdout nor a second
attempt at the official ranking. Sign this design before opening the records.
Freeze the code and independent readers before grading. No search, refit,
optional population, stopping for performance, field use or reserved data.

## Separation and inputs

Use only Bavaria in [CausalRivers](https://openreview.net/forum?id=wmV4cIbgl6),
the [locked release](../rivers/lock.json), archive SHA-256
4f779fa9222653af092046eacba39a955cc65638bfb70fb7e31a32d9d8373b55.
The archive custodian verifies the adjacency digest and 494 nodes, 490
links, no loops or duplicates. Preserve reciprocal links. Enumerate 2,493
weakly connected four-sets in the simple skeleton. Hash sorted decimal
ASCII IDs joined by commas with prefix `panel-v1:` using SHA-256.
In ascending digest then tuple order greedily retain disjoint sets.
Order stations within a set by SHA-256 of `alias-v1:` followed by one
decimal ASCII ID, ties by ID. Assign contiguous panel ordinals from zero.
This selection is maximal for this order, conditional on connectivity.

Only use the four discharges in the last simultaneous complete contiguous
672 quarter hours of October through December 2023 per panel, in the native
archive clock. Break on gaps, never impute or reselect on variation. No
metadata, geography, labels, dates, degrees or direction reach the learner.
Projector output is just the ordinal and the four anonymous channels in time
order, empty for an unavailable panel. Verify the calendar at projection.
Use an equivalent regular quarter-hour clock in Amarth.

Run the existing [PCMCI](https://doi.org/10.1126/sciadv.aau4996) adapter
once per valid panel (analytic ParCorr, lags 1–3, PC alpha 0.2, maximum
conditioning dimension 5, BH q at most 0.05, absolute effect at least
0.05, minimum q then largest magnitude then earliest lag). Preserve the
adapter's distinction between raw MCI p and adjusted q. Project one bit
per directed cross-channel link, keeping cycles. Missing data, provider
failure and a successful empty proposal are distinct. Never replace a
failed panel. Each panel contributes twelve ordered distinct questions,
including adjacencies. Retain all failures as unanswered in the denominator
and separately report valid conditional comparisons. Archive inconsistency,
invalid signatures, divergent delivery or a scoring invariant failure
blocks release of the affected result.

The target is directed reachability inside these four nodes. It is not
transport time, an intervention effect or a mechanism. Neither lagged
dependence nor silence proves structural presence or absence. An unmeasured
confounder, outside detour, nonstationarity or different lag can defeat
the interpretation. No CPDAG, correct skeleton, acyclicity or guarantee
of connectivity may be used for completing a certificate.

## Exact binary inspections

Seal the initial proposal, all response contingencies and tie rules before
the separate private adjacency job. One inspection discloses only the
presence of a specified directed link in the released graph. A negative
answer requires a complete reference. It says nothing about the reverse.
Access refusal is not a negative answer. No paid answer crosses questions,
plans, versions or panels. This is a stipulated offline information source.
Check all normalized answer prefixes through flat and ESKG test delivery.
Report their separate processing costs. They share the very same evidence.

For x to y, choose the first remaining z in alias order completing a proposed
x to z to y path, otherwise the first remaining alias. Call the other w.
Ask x to y. Stop on yes. Otherwise ask x to z. Fixed precommits the final
check to z to y if x to z was proposed, x to w otherwise. Adaptive uses
the just verified x to z instead. All spend one or three units. Resolve
only on a path of verified links or a verified cut. Otherwise abstain.
An independent reader checks unanimity over all completions including cycles.

Primary descriptive contrast is correct resolutions adaptive minus fixed.
Zero wrong certifications, zero overspend and zero fixed wins required.
Weak dominance follows from the design. A strict win requires no direct
link, a wrong x to z proposal and either a verified two-step path or no
outgoing link at x. Count both separately. Report raw link and path
quality, gains, lost correct answers, corrections, abstentions, disagreements
and counts by number of proposed relays. Also compare after a first no.
For each strategy report the exact mean over each of the two forced
intermediates at the same per-policy budget. Fixed retains its proposed
branch for each relay. Report both constant final branches separately.
Only a positive adaptive difference against uniform relay choice supports
a descriptive signal benefit. The mean is not two consultations for one.

## Imperfect information

A different question tests expected utility. With x,y fixed, let z,w be
the two remaining aliases in ascending order. The only possible arcs
on a simple path are xy,xz,zy,xw,wy,zw,wz, in that bit order, low first.
Keep **all 128 worlds**, including cycles, for every proposed mask. Assume
independent probability 4/5 of each proposal bit matching the corresponding
world bit. Each paid answer agrees with its own arc with probability 4/5
conditionally independently. These are stipulated sensitivity conditions,
never estimated reliability, q values or calibrated provider guarantees.

Freeze, for each mask, the prior and both answer trees. Compare the prior
alone, repeated one-step maximization of expected reduction in multiclass
Brier loss minus price, and the exact best fixed subset under that same
model, including stopping. Price 1/100 Brier per inspection, maximum 2/100,
no repeated arc. Prefer stopping on zero net gain, then fewer inspections
and lexicographic arc indices. Two-step optimality is not assumed for the
adaptive policy. No information is free to one policy alone.

Grade by exact integration over possible answers, first at nominal reliability
4/5, then at 1/2 without changing either policy. Run on valid real questions
and a synthetic census (uniform proposed mask, all truth masks weighted
by the stated product model). No random draws. Primary contrast is adaptive
minus best fixed expected Brier plus realized price, smaller is better.
Report gross Brier 2(p-y)^2, expenditure, ten-bin absolute calibration error
(left-closed, include 1 in the last bin), coverage, errors, corrections,
regressions and lost coverage against the prior. Under unit wrong-decision
loss and 1/4 abstention loss, answer only below 1/4 or above 3/4. The
census checks model implications. Network performance measures misspecification
on one exposed system. No independent sampling, significance claim or
production threshold. Do not select a winning regime or revise the model.

## Interpretation

[Howard](https://doi.org/10.1109/TSSC.1966.300074) motivates pricing
information for a particular decision. [Agrawal et al.](https://proceedings.mlr.press/v89/agrawal19b.html)
target causal structure queries. [Krause and Guestrin](https://arxiv.org/abs/1401.3474)
distinguish conditional plans from subsets. [Golovin et al.](https://arxiv.org/abs/1010.3091)
study noisy tests. None of their approximation guarantees is presumed here.
This study asks questions, not interventions. For identification under latent
confounding, [Jaber et al.](https://proceedings.mlr.press/v97/jaber19a.html)
require richer structure. Never turn a high posterior into identification.
