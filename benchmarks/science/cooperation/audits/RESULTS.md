# Development replay evidence

This is exploratory, under the [signed protocol](README.md) at
`1a60c1da31aec96e393633fb56878b7f57419dc3`. Implementation
`7f810ddca9a276fe1d39fe76529adc849319bfaf` uses coordinator-provided
package visibility from `90dcec75`. The two commits passed signature checks.
No validation or test cohort entered this experiment.

## Reproduction

The original public synthetic pilot used [BuildBuddy e0ad315e](https://app.buildbuddy.io/invocation/e0ad315e-aacf-45a5-8a40-d0c7edbabbb7),
tree `802591190e9a450bc119e240ebf66a9140c0735e`. Exporting its five
digest-checked pre-outcome artifacts with the pinned Python environment
reconstructs the checked-in fixture. No additional downloads or model fit
are needed for the replay.

```sh
# From the repository root, using the physical path to the saved inputs.
PYTHONPATH=benchmarks uv run --offline --no-sync python -m \
    science.cooperation.audits.pilot "$PILOT_DEVELOPMENT" | \
    cmp - benchmarks/science/cooperation/audits/pilot.jsonl
```

Use BuildBuddy only for these Bazel tests. The last target is manual.

* `//benchmarks/science/cooperation/audits:design_test`
* `//benchmarks/science/cooperation/audits:freeze_test`
* `//benchmarks/science/cooperation/audits:development`

The tests cover all assignments and pairs of confirmations for a four-unit
model with heterogeneous effects and deliberately inverted forecasts.
The exact sample-averaged expectation and conditional variance checks hold
for this finite example. The main replay fixes all 100 environments, 24
bookings per environment and the same six confirmations for every
two-phase method. Full assignment labels remain with the synthetic grader.
The public key and all data are reproducible, so this separation relies on
the trusted control flow. It offers no protection against hostile workers.

## Observations

All three targets passed on [BuildBuddy ef1abfc3](https://app.buildbuddy.io/invocation/ef1abfc3-297d-4740-a56f-73dcbb04fed4),
tree `2621a1192b945d9c562bb6bbb5d99154d01c792b`. Archived artifact sizes,
hashes, sample schedules, source bindings and capped losses were rechecked.

**No demonstrated LI advantage.** Mean paired HGB minus LI loss was
0.007585 with a descriptive bootstrap interval of [−0.000252, 0.017767].
The interval includes zero and the point estimate falls below .02. The
flat same-odds calculation reproduced LI to maximum absolute discrepancies
of 6.67e−16 for scores and 5e−16 for estimates. The working model and prior
determine this marginal. Numerically exact integration cannot certify calibration.

| Six checks | Capped loss | Bias | RMSE | Brier | Estimated audit variance | Actual design variance |
|---|---:|---:|---:|---:|---:|---:|
| Prior .5 | .473127 | .144923 | .842454 | .250000 | .610030 | .615788 |
| HGB | .286796 | .137954 | .648415 | .075489 | .178395 | .228499 |
| LI exact | .279211 | .145694 | .640033 | .073456 | .168170 | .218379 |
| Flat same odds | .279211 | .145694 | .640033 | .073456 | .168170 | .218379 |
| Screened HGB | .267414 | .124541 | .564046 | .050942 | .102677 | .139778 |
| Screened LI | .259477 | .133228 | .558531 | .049539 | .096444 | .133358 |

All six-check estimates completed, including two one-group samples.
The recorded bias is the mean realized signed error. Audit variance
estimates from six checks materially understated the finite-population
values in this draw. Averaging uncapped MSE analytically over uniform samples
adds actual design variance to the all-verified MSE of .241015, giving
.469514 for HGB and .459394 for LI. These conditional results leave the
assignment and outcome realizations fixed. No interval coverage is established.

| Capped loss by environment | n | Prior .5 | HGB | LI | Screened HGB | Screened LI |
|---|---:|---:|---:|---:|---:|---:|
| Ambiguous | 15 | .444493 | .573710 | .576051 | .444493 | .444493 |
| Comparable | 22 | .459550 | .200194 | .181417 | .200194 | .181417 |
| Near exact | 18 | .426587 | .292609 | .293740 | .292609 | .293740 |
| Stable | 25 | .537386 | .299079 | .290029 | .299079 | .290029 |
| Stale | 20 | .471100 | .146288 | .137556 | .146288 | .137556 |

The common challenge switched source 21 times. The development-informed
screen abstained from linkage exactly on the 15 complete-redraw panels.
Both unguarded models performed worse than audit-only there. This is a
known failure mode on exposed data. Neither the source policy nor the
screen is qualified for deployment.

| Different budgets | Checks | Refusals | Loss | Available bias | Available RMSE |
|---|---:|---:|---:|---:|---:|
| HGB hard | 0 | 8 | .325925 | .101039 | .592666 |
| LI hard | 0 | 11 | .320613 | .062702 | .560086 |
| Grader | 24 | 0 | .228111 | .107691 | .490933 |

All hard refusals lacked reconstructed overlap and cost one each. Direct
DoWhy and Amarth agreed exactly on the 92 and 89 admitted fits respectively.
Comparisons with these routes change both estimator and verification budget.

## Cost and retained evidence

The development target took 28.9 s. From entry to report assembly, elapsed
time was 2.950 s, process CPU 2.931 s and peak process RSS 318652 KiB.
One simulation supplied 600 shared confirmations. HGB and LI correction
times in microseconds (median, p95, p99 with inclusive interpolation) were
(40.33, 58.42, 65.64) and (34.31, 47.71, 71.20). Fixed order and shared
warm state preclude speed claims. Neither acquisition nor scoring-service
latency is included in correction times.

| SHA-256 input or output | Digest |
|---|---|
| pilot.jsonl | `d4c108b2e5e25dbd2aabf7debb5fc798f14d8014a455e40cbb793e863fee0bdc` |
| forecasts.json, sealed before release | `5d8ffa72bce3a768bc3d5cfeb78b85971f6fe8a283e09b6bc785b2bab5ac9102` |
| confirmations.json | `b9c89214181c1ad400b956b543dfe4a6e93ae8a08a9590a3b5f9217617186b4b` |
| estimates.json | `957efad6e4509aa4f2d2118de9946ceba1714a49221f7862164afe1072e6cd19` |
| grades.json | `c92f77752b8fff97d6f8923b115096f6075ca6e2d4ab1c8d2b7cf87e451bcbe1` |
| summary.json | `bc7cbde1d281a30c4cd98ab72bef8cf6b5c1a5267eb0d4f2efcdfa5054251da1` |

Estimates, grades and summaries include timings that will vary on rerun.
