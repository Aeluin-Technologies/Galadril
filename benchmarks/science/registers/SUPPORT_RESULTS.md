# The fitted mass misses important assignments after damage

At identical counts of distinct tables, ranking by fitted probability
recovered **192 of 300** full true assignments against **193** in the
original draws. The model assigned more mass to every ranked set or tied
the original. That numerical guarantee did not improve observed coverage.
The [signed retrospective protocol](SUPPORT.md) at 9960ebf9 keeps the
original [triad evidence](CHECK_RESULTS.md) separate from any new holdout.

| Profile | Mean tables | Hits in draws / 100 | Matched hits | Gained, lost | Paired change, 95% interval | Omitted mass, draws → matched | Brier, draws → matched |
| --- | ---: | ---: | ---: | ---: | --- | --- | --- |
| Stable | 17.52 | 90 | 92 | 2, 0 | +.02 [0, .05] | .0690 → .0472 | .0916 → .0740 |
| Direct damage | 48.15 | 17 | 16 | 2, 3 | −.01 [−.05, .03] | .2511 → .1681 | .4652 → .5801 |
| Bridge damage | 33.96 | 86 | 84 | 0, 2 | −.02 [−.05, 0] | .1552 → .1034 | .1266 → .1381 |

The Brier score grades membership in each method's own proposed set.
The event changes with the set. Under direct damage the matched method
predicted 83.19% coverage on average and achieved 16%. The frozen
logistic scores were trained on stable measurements. The original
experiment shifts direct field redraw from .20 to .65 without retraining.
A wrong likelihood and finite sampling can cause different failures.
No profile establishes a positive paired coverage gain at matched cost.

The extra 128-distinct-mask control included 100, 32 and 93 truths.
Its paired changes were +.10 [.05, .16], +.15 [.08, .22] and +.07
[.02, .12]. It would consume 38,400 conditional table fits across the
three profiles, compared with 9,963 for the original or matched sets.
No extra table was actually fitted here. Under direct damage, even this
larger set missed 68 truths and reported mean omitted mass .0896.
Use the diagnostic to expose model limitations. Do not select or
authorize a causal conclusion from a high-mass set.

## Reproduction

[BuildBuddy](https://app.buildbuddy.io/invocation/b17dad32-8660-4cb2-af20-2d75f64c17d5)
ran the uncached manual targets in `//benchmarks/science/registers`.
The four targets `support_test`, `triad_test`, `checks_study` and
`support_study` passed. A separate industrial target failed to build
in this invocation. The combined source tree was
`9c3cacb6a1ac521925509abd0fe3b1514cea0ac0`. The registers directory
matches `5de6bbcab81acdcffbda181884519c4d0af35df4`. All three stream
digests matched the [original pins](collection.py). The ordered
support.jsonl SHA-256 is
`755a179ad42e8cc4915175a9b4bce5b8bf5f53d2072a8eb823c4bf9a4814d3d4`.
Keep results.json, model.json, worker.json, three binary streams and the
private truth masks. Per-profile bootstrap seeds in table order were
13624075402273262597, 5887792348355098769 and 15581461530054767116.
Intervals use 10,000 paired environment draws with no multiplicity claim.

| Profile | Transfer wall, s | Combined projection p50, ms | p95, ms | p99, ms |
| --- | ---: | ---: | ---: | ---: |
| Stable | 6.01 | 2.288 | 3.659 | 3.990 |
| Direct damage | 6.21 | 2.500 | 3.589 | 3.913 |
| Bridge damage | 5.72 | 2.159 | 2.379 | 3.284 |

Each transfer covers 2,400 bookings, including the archived bytes.
Projection covers all three designs per environment. One AMD EPYC
worker exposed 11 CPUs. The parent recorded peak RSS 181,944 KiB
and 10.01 CPU seconds between samples. These counters omit child
CPU and concurrent child memory. The study target took 38.6 seconds.
