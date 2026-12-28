# Separating identity alternatives in the register study

[Prespecified checks](CHECKS.md) at a244ec62 on the [existing triads](TRIADS.md).
These are retrospective development measurements. The same responses
determine which alternatives disagree **and** enter the post-selection
diagnostic. No independent effect validation follows.

## Why ask for more evidence?

The [triad replay](https://app.buildbuddy.io/invocation/e18d597b-e61a-448a-95ad-f853d5c8bb4b)
retained 7,200 booking records and 921,600 ordered three-record partitions.
It formed 38,400 joint assignments within 300 environments. Amarth and direct
DoWhy 0.14 agreed on 9,963 distinct within-environment contrasts. None lacked
group support. The following losses include the full charge for an unresolved
point estimate. Lower is better. The last column is a paired exploratory
95% bootstrap interval for matched minus sampled loss, resampling environments.

| Profile | Direct HGB | Matched HGB | LI sampled | LI exhaustive | Matched minus sampled |
| --- | ---: | ---: | ---: | ---: | --- |
| Stable | .18335 | .17604 | .18997 | .18321 | −.01393 [−.04008, .00571] |
| Direct fields damaged | .46757 | .25380 | .30539 | .27553 | −.05160 [−.09595, −.00981] |
| Auxiliary fields damaged | .20718 | .20364 | .19438 | .19660 | +.00926 [−.00765, .02766] |

The auxiliary measurements reduce loss by .21377 [.14466, .28450] within
HistGradientBoosting when direct fields are damaged. Under equal information
LI reduces false links from 33 to 23 in that profile but recall drops from
.678 to .651 and five environments are unresolved. These refusals contribute
−.02897 and the remaining 95 contribute −.02262 to the paired difference.
The exact decision also fails to establish an advantage. The earlier
[two-record regression](RESULTS.md) remains separate.

## A finite question with a limited guarantee

The [first budget run](https://app.buildbuddy.io/invocation/9be13c51-c9df-4066-9171-9821e273fe77)
uses the same 128 draws for each of the 24 bookings per environment.
HiGHS returned an optimum for every nonempty problem. Checking those
positions would distinguish all discordant pairs **within the retained
alternatives**. The baseline uses exactly the same number of checks per
environment. The percentage is its expected fraction of discordant pairs
left unresolved, averaged equally over ambiguous environments.

| Profile | Both signs / 100 | Checks in total | Mean per ambiguous environment | Maximum | Uniform baseline unresolved |
| --- | ---: | ---: | ---: | ---: | ---: |
| Stable | 13 | 38 | 2.92 | 7 | 78.17% |
| Direct fields damaged | 41 | 199 | 4.85 | 11 | 51.60% |
| Auxiliary fields damaged | 26 | 101 | 3.88 | 9 | 62.74% |

The other 220 environments require zero checks for this finite question.
No identity was actually checked. The 338 positions form one set of optimal
witnesses, without uniqueness or authority to acquire them. The 24-check
bound for all possible assignments includes cases without group support.
The random baseline concerns pair separation, not the probability that
additional information reveals the right sign.

| Profile | Full allocation represented / 100 | Compatible only on checked positions | No compatible alternative | Disagreements among compatible projections |
| --- | ---: | ---: | ---: | ---: |
| Stable | 90 | 10 | 0 | 0 |
| Direct fields damaged | 17 | 74 | 9 | 0 |
| Auxiliary fields damaged | 86 | 13 | 1 | 0 |

Only 193 full allocations are represented. Of the 107 missing allocations,
97 yield a compatible projection without establishing membership. Ten lack
even a compatible projection. The zero observed disagreements concern the
empirical difference of means with the true allocation. The individual
true allocation is available only to the grader. An observed agreement
cannot justify extrapolating to unrepresented alternatives. The negative
unit control demonstrates that compatible projections can have opposite
signs. No graph, identity, causal effect or intervention is authorized.

## Reproduction

Use the manual BuildBuddy target `//benchmarks/science/registers:checks_study`
with test caching off and retain the three LI streams, plans.jsonl,
checks.json and worker.json. Verify plans SHA-256
`42af1db55622daa2167ffb5ae56b9351ec795410f4ffe9fadae26dd24d5ad494`
and check the ordered alternatives against the triad study's conditional
tables. Compare the same eight possible pair predictions before transfer.
The first run used 25.95 seconds through plan freezing, including training
and transfer, and a parent peak of 326,768 KiB. This is a shared-worker
measurement, with no price for real verification or operational latency.
