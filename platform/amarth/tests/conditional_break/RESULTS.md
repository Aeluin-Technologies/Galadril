# Fixed-horizon conditional screen, synthetic replication 1

## Scope and reproducibility

The [frozen protocol](PROTOCOL.md) compares two alternative screens
on identical 384-tick tapes. Dates vary independently and stay hidden
during screening. These are fresh simulations from an exposed family.
The earlier [regime experiment](../../REGIMES.md) remains separate.

| Evidence | Revision |
|---|---|
| Baseline | `2133b449a6a0dc31f28e71e240b8bb6acfd9d5de` |
| Protocol and oracle test | `3766a2fbb84d60b6ffb244f2aec68700fdc1c9c1` |
| Implementation and generator | `3ac878740438629419d66667ccd569210ac7a332` |
| Source tree | `528e6061b50f23485def4e086149e822414e467c` |

The [initial contract test](https://app.buildbuddy.io/invocation/ef0f68ff-acf1-403c-b074-d7659c83afc2)
failed on the missing module. Replay both targets on BuildBuddy at the
implementation revision with `--nocache_test_results --test_output=all`.

- `//platform/amarth/tests/conditional_break:contract_test` compares
  the full scan to direct least squares and checks all 400 tie counts.
- `//platform/amarth/tests/conditional_break:study` emits one
  `conditional.jsonl` record per independent tape. The generator and
  [paired study](study.py) retain dates for grading, input digests,
  simulation seeds, scores, alarms, warnings, failures and timings.
  Timings vary across replays and affect the artifact digest.

## Decision

**Scientific acceptance failed.** The candidate raised 115 alarms in
2,000 unchanged series. The protocol allows at most 100. Both targets
completed on [BuildBuddy](https://app.buildbuddy.io/invocation/a506a753-e5a7-41a2-acc1-d06bd9bb0c24).
The study explicitly reports `scientific criteria met False`.
The original archive has SHA-256
`0f970f1f77e7b5c3fc8c3624f73afd2de873049ab02bda95701e55dd2dca1187`.
All 3,400 paired tapes had distinct digests and calibration seeds.
All 6,800 attempts completed without errors, warnings or refusals.

| Unchanged series | Existing alarms (Wilson 95%) | Conditional alarms (Wilson 95%) |
|---|---:|---:|
| No cross-lags | 0/1,000 (0–0.38%) | 68/1,000 (5.40–8.53%) |
| Feedback | 0/1,000 (0–0.38%) | 47/1,000 (3.55–6.19%) |
| Pooled | 0/2,000 (0–0.19%) | 115/2,000 (4.81–6.86%) |

The pooled rate of 5.75% passed the 3–7% band. Its interval includes
5%, while the no-cross-lags interval excludes 5%. The rank argument
bounds the rejection probability over samples and independent simulation
under the specified null in exact arithmetic. An empirical count may
exceed its expectation. The separate observed-count gate still failed.

| Changed series | Existing alarms | Conditional alarms | Existing MAE | Conditional MAE |
|---|---:|---:|---:|---:|
| Weak reversal | 0/1,000 | 296/1,000 | Undefined | 44.605 |
| Strong reversal | 200/200 | 200/200 | 0.435 | 2.305 |
| Noise scale alone | 10/200 | 21/200 | 2.500 | 72.714 |

MAE is mean absolute date error in ticks among alarms only. For weak
reversals, 704 pairs had neither alarm, 296 had only the conditional
alarm, zero had only the existing alarm and zero had both. The paired
difference was +29.6 percentage points with a one-sided 95% Hoeffding
lower bound of +21.86 points, above the 10-point criterion. The candidate
missed most weak reversals and localized strong reversals less precisely
despite passing both strong criteria. It also responded to noise alone.
For noise changes the paired cells in the same order were 172, 18, 7, 3.

All 1,000 weak tapes were identical under two constructions with different
intervention effects on the recorded variable. They count once each.
No alarm distinguishes those constructions or licenses attribution.

## Resource costs and limits

| Screen | Wall s | CPU s | p50 ms | p95 ms | p99 ms |
|---|---:|---:|---:|---:|---:|
| Existing | 8.130 | 8.054 | 2.317 | 2.741 | 3.710 |
| Conditional | 8.424 | 8.362 | 2.428 | 2.808 | 3.535 |

Per-attempt wall quantiles use linear interpolation over 3,400 records
per screen. The study loop took 17.652 s including generation and writing
results, within 480 s. Peak process RSS was 134,464 KiB on Linux.
One shared process ran existing first, then conditional on each tape,
with one BLAS thread. These descriptive times cannot establish a speed
advantage or predict service latency.

Keep the candidate test-only. Do not select or combine screens after
inspection, change the threshold on these results, or infer validity
for repeated monitoring, other innovation laws or industrial data.

## Independent review and archive checks

Independent source review accepted the [exchangeability argument](https://jeanmariedufour.research.mcgill.ca/Dufour_2006_JE_MCT.pdf)
under the registered assumptions. A data-dependent numerical refusal
can only remove alarms when it stays in the denominator and triggers no
fallback. No guarantee conditional on acceptance, seed selection or
finite-precision behavior near singularity follows. The review preceded
results and does not constitute independent empirical replication.

The reviewer flagged two reporting issues. The harness records every
`ValueError` as a refusal, which could conceal implementation failures.
Checking the raw statuses and warnings found zero such cases. Future
panels should isolate explicit domain errors and fail on unexpected
exceptions. The emitted counter omits unobserved cells. Recounting the
archive gives all cells below, including zeros. No tapes were rerun.

| Series | Neither | Existing only | Conditional only | Both |
|---|---:|---:|---:|---:|
| No cross-lags | 932 | 0 | 68 | 0 |
| Feedback | 953 | 0 | 47 | 0 |
| Pooled unchanged | 1,885 | 0 | 115 | 0 |
| Weak reversal | 704 | 0 | 296 | 0 |
| Strong reversal | 0 | 0 | 0 | 200 |
| Noise scale alone | 172 | 7 | 18 | 3 |
