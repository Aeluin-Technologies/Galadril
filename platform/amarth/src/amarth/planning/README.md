# Planning shared observations

The experimental `amarth.planning.review_panel` prices observations after one
[verified study transition](../../../INVESTIGATION.md). Use it privately,
after independently authorizing both exact documents and authenticating
the expected digest of a `PanelBasis`. Recheck currency, purpose, read and
influence rights on every use. No authorization, intervention, publication,
statistical decision or new graph orientation follows from a quote.

## What one price buys

In `fixed_observational_panel_v1`, register the population, field definitions,
fixed sample count, collection process, time horizon and analysis assumptions
before observing any follow-up outcomes. Bind that protocol by digest.
All columns must refer to the same fresh, completely observed cohort of
independent units, at scale one with no lag. Register exactly one positive
integer cost per declared variable for that whole cohort. Prices add across
columns with no setup charge, discounts or interactions. Missing or forbidden
measurements require a new admitted design. Keep all prices and the available
budget in one accounting unit, at most 2⁶³ − 1. Reject a minimum above this
limit. A positive shortfall means no complete panel fits. Do not silently drop
a rival, test or required conditioning variable.

## Exact selection

A graph pair is eligible when its replayed v2 probe has a witness or tied
alternatives. A panel covers the pair if it contains both endpoints and
every conditioner of at least one such witness. The objective minimizes
the sum of distinct column prices subject to covering all eligible pairs.
It preserves the original probes and any separate randomized requests.
No eligible pair yields no quote. Lexical order serializes all tied minima.

Each witness contributes a rival-pair bit to the subset of fields it requires.
For each field, union every subset's bits into its extension by that field.
After processing all fields, each panel contains the bits of every included
witness. The full roster's bits therefore specify complete coverage. With
at most twelve fields, six pairs and 660 witnesses per pair, this requires
at most 4,096 panel masks and 12 × 4,096 field checks for the closure.

In the [regression](../../../tests/test_study.py) with graphs
`{x→y, m→z}`, `{x→z, m→y}`, `{x→y, x→z, m→z}` and prices
`x=1, m=2, y=4, z=8`, choosing each pair's cheapest witness and merging
columns costs 13. The shared panel `{x,m,z}` costs 11. This comparison
concerns potential challenges under a stated tariff. It measures neither
real acquisition costs nor statistical performance.

## Limits

Under the Markov assumption, a [d-separation](https://dang.cs.technion.ac.il/journal_papers/geiger1990identifying.pdf)
implies an independence. The rival can still generate that independence
through cancellation. Bounded search exhaustion leaves the pair unresolved.
The policy assigns no probabilities to graphs and never infers power from
prices. It optimizes only over the witnesses retained by the existing search.
A cheaper conditional test could lie outside its first nonempty stratum.
Before acquiring any data, independently review applicability and preregister
the tests, power, multiplicity control and stopping rule. Do not reuse the
randomized budget's alpha or count overlapping measurements as replication.

## Optional simultaneous power bound

Register `MarginalDesign(profile="paired_concordance_v1", minimum_tau_bps=5000, subjects=448)`
inside `PanelBasis.marginal` only for a suitable marginal design. Include all
distinct marginal witnesses from the replay in the multiplicity family,
including tied possibilities. Only run tests whose two endpoints were
collected. A repeated pair is a single test. Decline this power profile if
any observational witness has a conditioner. With no design attached the
price remains available and `meets_design` is false.

Use fresh iid units from a fixed population. Pair consecutive units in an
order fixed independently of their values. Discard a final unmatched unit.
Use every resulting pair, with no early stopping, reassignment, missing data,
prior data, shared units across pairs, selection or repeated looks. For each
column pair let S be +1 for concordance, −1 for discordance and 0 for ties.
Its population mean is [Kendall tau-a](https://itl.nist.gov/div898/software/dataplot/refman2/auxillar/kendell.htm).
Independence gives zero mean. For a registered minimum absolute tau d in
(0, 1], reject at absolute sum of S at least ceil(Nd/2), using N disjoint
pairs. The quote computes the threshold without reading observations.

With m distinct tests, [Hoeffding's inequality](https://doi.org/10.1080/01621459.1963.10500830)
and the union bound give a probability at most 2m exp(−Nd²/8) that any
sample mean misses its population mean by d/2 or more. Outside this event
no true independence is rejected and all measured alternatives of magnitude
at least d are detected. This requires no independence between tests.
Use k = ceil(log₂(40m)) and require N ≥ ceil(8k/d²). As e > 2 this gives
family error at most .05 and joint power at least .95 for those alternatives.
The integer rule is conservative. It does not minimize sample size.
A shortfall withholds the threshold. `meets_design` also requires the panel
price to fit. Reprice the entire cohort when its size changes.

Three possible probes require 448 subjects at d = .5 and 11,200 at d = .1.
Even infinite data cannot guarantee detection outside the stipulated family.
For continuous X symmetric about zero, Y = X² is determined by X. Reflecting
both independent X draws leaves Y fixed and reverses the concordance sign,
so tau is zero. With no ties the sign distribution matches the independent
null exactly. No non-rejection establishes independence or equivalence.
