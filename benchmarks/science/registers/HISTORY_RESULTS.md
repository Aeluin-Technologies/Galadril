# Historical correction helps under direct damage and raises false merges

**Keep the correction offline.** The [signed design](HISTORY.md) at
0f26446d asks whether an independent history of field agreements improves
receipt ownership predictions on the already exposed [triads](TRIADS.md).
With damage to direct fields, the reduction in Brier loss was .03307
[.02488, .04131], above the prespecified .02 development margin.
False merges rose from **19 to 141** among 1,212 true negatives.
The result supports a narrow predictive benefit under the simulated
measurement change. It fails to establish safe linkage, superior causal
inference or independent confirmation.

## Receipt ownership

Each row covers 2,400 current bookings in 100 independent environments.
The event is a match on edge 01. Positive gain means lower Brier loss
than the unadjusted LI exact calculation. The interventions are separate
pairs against an unchanged baseline. The transport pair uses histories
from the same observation regime. The stale pair uses the prespecified
different regime. The baseline ignores all history and gives identical
predictions under either history. Every history contributes nine counts
from 432 agreement bits across 48 disjoint prior bookings.

| Current regime | History adjustment | Brier | Paired gain, 95% interval | Precision | Recall | False merges |
| --- | --- | ---: | --- | ---: | ---: | ---: |
| Stable | None | .02136 | — | .98825 | .95691 | 14 |
| Stable | Transport | .03067 | −.00931 [−.01331, −.00580] | .97333 | .94959 | 32 |
| Stable | Stale | .04986 | −.02850 [−.03368, −.02338] | .89843 | .97805 | 136 |
| Direct damage | None | .12451 | — | .97577 | .64394 | 19 |
| Direct damage | Transport | .09144 | +.03307 [.02488, .04131] | .88010 | .87121 | 141 |
| Direct damage | Stale | .14999 | −.02549 [−.03667, −.01498] | .91591 | .67845 | 74 |
| Bridge damage | None | .03947 | — | .98302 | .91325 | 20 |
| Bridge damage | Transport | .04208 | −.00261 [−.00710, .00173] | .95743 | .94006 | 53 |
| Bridge damage | Stale | .04959 | −.01012 [−.01438, −.00630] | .97064 | .91246 | 35 |

The direct-damage transport estimate averaged .649 on edge 01 with
RMSE .078 against .65. Its auxiliary estimates had RMSE .121 and .121
against .20. Raising the assumed direct damage makes disagreement less
decisive and moves more pairs above the fixed symmetric decision threshold.
Both true and false positive counts rise. Stable data already fit the
working channel. Updating it with noisy counts can hurt. Among 300 fitted
edge rates per transport profile, 25, 16 and 6 reached a constraint
boundary in table order. The [full results](history_results.jsonl)
retain edge estimates, errors, denominators, seeds and provider times.

## Conditional sensitivity

The [earlier support study](SUPPORT_RESULTS.md) found that maximizing
fitted mass alone missed the true assignment. Here every method ranks
exposure masks at the same per-environment count as the original sample
of distinct tables. Hits count complete true allocations in that set.
Omitted mass refers to each method's own fitted law. The effects use a
separate hard decision per booking. All 900 conditional estimates were
accepted with zero ties, unresolved environments or empty groups.
Amarth and direct DoWhy 0.14 agreed with the empirical contrast to 1e-9.

| Current regime | Adjustment | Hits / 100 | Mean omitted mass | Bias | RMSE | Capped loss |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Stable | None | 92 | .04716 | +.02802 | .43801 | .18321 |
| Stable | Transport | 86 | .09889 | −.00509 | .44173 | .18546 |
| Stable | Stale | 68 | .54395 | −.06816 | .41154 | .16163 |
| Direct damage | None | 16 | .16809 | −.26659 | .55287 | .27553 |
| Direct damage | Transport | 34 | .66745 | −.17695 | .51436 | .25083 |
| Direct damage | Stale | 11 | .36682 | −.31164 | .55807 | .27691 |
| Bridge damage | None | 84 | .10336 | −.11492 | .45283 | .19660 |
| Bridge damage | Transport | 83 | .15212 | −.11649 | .44253 | .19583 |
| Bridge damage | Stale | 73 | .16062 | −.12603 | .44025 | .18603 |

Under direct damage the corrected model predicts mean coverage .33255
and achieves .34. This average agreement cannot establish calibration.
In stable data stale history decreases capped effect loss yet increases
false merges nearly tenfold. The conditional effects concern estimated
assignments. These secondary results are descriptive. No assignment,
mechanism or claim about the operational value of ESKG follows.

## Missing safeguards

The estimator requires the half-match prior and the known redraw family.
The [linkage likelihood ratio](https://www.census.gov/content/dam/Census/library/working-papers/2002/adrm/rrs2002-05.pdf)
is applied to synthetic measurement bundles with independent fields given
a whole state. The [exhaustive control](history_test.py) covers all 512
binary patterns with two parameter shifts. It assumes the starting law
is exact for those fields. Actual LI uses fitted logistic scores, leaving
model error. Each fitted rate is fixed within its environment. A random
shared rate would require joint integration across bookings. Paired
resampling captures variation from refitting separate histories across
environments. It does not provide posterior uncertainty for a single rate.

The data generator controls transport. No method detected a change point
or chose when to reuse history here. The two histories share random seeds.
Conditional redraws consume different numbers of variates, so the resulting
fields need not coincide. The host can access synthetic truth in process.
Only pre-outcome inputs enter prediction. This study has no live history
journal or distributed authority. The corrected weights are derived
sensitivity results, with no transfer back to LI or automatic activation.

## Replay and cost

[Uncached BuildBuddy execution](https://app.buildbuddy.io/invocation/e4a780c9-8ba0-4653-9487-5ad62397a4ce)
passed `//benchmarks/science/registers:history_test`, `:grading_test`,
`:support_test` and `:history_study` for source tree
`74f2d3197f3b3684b9319eeff74ec68c2a5ac12e` at
`ffb9836cf3032c456f196e66e237f272b1433c66`. Retain model.json, the
three [pinned binary streams](collection.py), forecasts.jsonl, worker.json
and per-profile fits, truth and results. The frozen forecasts SHA-256 is
`58bdca38c1bdf963a04d015f360bd5a8e811ad3c2a7593d09e41672c55c9dbb6`.
The [aggregate JSONL](history_results.jsonl) is the three result lines
in execution order, LF terminated, SHA-256
`162756f7187260f8ccc0f7c69e21efd49211b5df8a3aa650360b86b016482ac4`.
Exclude clocks from byte comparisons on replay. The 10,000 paired
environment bootstrap draws use seeds 13004074592565926644,
16260932328098578889 and 8690084375526242419 in profile order.

| Profile | Shared LI transfer, s | Generate both histories, ms/env | Original projection, ms/env | Transport, ms/env | Stale, ms/env |
| --- | ---: | ---: | ---: | ---: | ---: |
| Stable | 5.231 | 4.38 | 2.34 | 2.50 | 2.41 |
| Direct damage | 5.203 | 4.57 | 2.60 | 2.70 | 2.57 |
| Bridge damage | 7.704 | 10.06 | 3.49 | 3.72 | 3.73 |

Projection includes ranking. The AMD EPYC worker exposed 11 CPUs.
The parent used 20.44 CPU seconds, with peak RSS 321,660 KiB over
37.17 seconds between samples. These counters omit children. The target
took 62.0 seconds. A shared private benchmark cannot price real data
collection or qualify throughput in production.
