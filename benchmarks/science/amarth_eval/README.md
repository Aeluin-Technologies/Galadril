# Private Amarth scoring

Run the package's two small test targets with BuildBuddy. The library is
private and test-only. It imports the existing benchmark contracts and
metrics and has no engine dependency. Never mount this package, reference
keys or generator state in a worker. The caller must enforce worker
isolation and seal predictions, including failure dispositions, before
the private coordinator opens references.

- `evaluate` compares a complete keyed cohort under one frozen event
  definition. Use separate cohorts for discrepancy alarms and any
  classification of a particular missing factor. Empty truth roots exclude
  only the ranking task. Abstentions and failures miss eligible roots and
  positives. Answered risk is conditional classification error. Brier and
  ten equal-width reliability bins use submitted event probabilities only,
  with the right endpoint 1 assigned to the final bin. Never submit p-values,
  q-values or rank scores as probabilities.
- `effects` requires one estimand, scale and nominal level. Compare points
  only against known synthetic effects. A reference of None denotes verified
  nonidentification. Record unsupported claims and missed estimands separately.
- `structure` uses aligned directed layers. It preserves the existing
  directed SHD, exact lag F1 and unique-delay convention. Its separate
  multi-lag MAE minimizes absolute error over maximum-cardinality matches
  for each ordered pair including self-history. The per-pair bound is 512
  lags per side and the dynamic program costs O(mn) time and O(max(m,n))
  space. Skeleton F1 excludes loops. Orientation is the fraction of common
  non-loop adjacencies with the same set of directions. Do not orient a
  partial class or collapse a bow for this scorer.

Run each shift regime separately on the same preregistered cohort. Use the
existing paired block scorer for valid paired comparisons. Preserve the
official causRCA and CausalRivers results in their own columns. The
synthetic tests exercise scoring arithmetic and a swapped reference key.
They cannot certify execution isolation, a release fence, external benchmark
performance or any engine's accuracy.

## Native timed causRCA comparison

[Recorded aggregates](timed.jsonl) cover the complete
[locked release](../causrca/lock.json). This exploratory ranking profile
uses a supplied diagnosis time. It does not evaluate detection time, the
independent paired sign tests, graph identification or deployment.

The private coordinator uses all 145 ordinary training logs. For every
observed channel, each log contributes at most one vote. A vote covers
the terminal fault state when the state occurred in that ordinary log,
or lies inside that log's observed numeric range for counters and continuous
signals. Absent channels contribute neither votes nor exposure. The
coordinator takes the last update in publication order through the inclusive
diagnosis cutoff and sends only anonymous channel indices, covered and
observed log counts and final update times. It applies no panel, subsystem
or ground-truth filter. The training logs and digital twin runs come from
different operating regimes. Rare states can reflect this difference.

The [native worker](../../../platform/amarth/native/reasoning/diagnose.rs)
keeps states with at least ten reference logs and at most 10% support.
It orders by ascending support fraction, then earliest final update and
numeric alias. Empty output is an abstention. A worker failure invalidates
the entire comparison. No graph, expert information or fault labels enter
ranking. These choices were fixed before this run's reference read.

### Results and original controls

The [unchanged autonomous controls](../causrca_eval/baseline.jsonl)
use the same decision points and populations, with a different method
that requires no ordinary training sample. The expert controls remain a
separate assisted task. The table uses upstream all-causes Prec@1 and
any-root Accuracy@k on all runs. MAP uses answered runs only. See the
[official conventions and published discrepancies](../causrca_eval/README.md).

| System | Slice | Answered / runs | Native Prec@1 | Control Prec@1 | Native Accuracy@1 | Native Accuracy@3 | Native MAP@3 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Coolant | All | 25/25 | 0 | 0.0800 | 8/25 | 12/25 | 0.1744 |
| Hydraulics | All | 41/41 | 0 | 0.0244 | 0/41 | 16/41 | 0.1104 |
| Probe | All | 34/34 | 0 | 0 | 0/34 | 0/34 | 0 |
| Coolant | Held out | 6/6 | 0 | 0 | 4/6 | 6/6 | 0.4028 |
| Hydraulics | Held out | 3/3 | 0 | 0 | 0/3 | 2/3 | 0.1389 |
| Probe | Held out | 5/5 | 0 | 0 | 0/5 | 0/5 | 0 |

All 100 runs completed, with zero abstentions. Native full-cohort Prec@1
fell below both nonzero controls. Probe had no native top-three hits.
The 14 held-out runs overlap the full cohort. Each held-out subsystem
contains only one scenario. The comparison cannot support generalization
across scenarios or establish an advantage.

After the predictions were sealed the private evaluator used the 14
validation answers to estimate a single constant probability for any-root
top-one correctness conditional on answering. With four hits, Jeffreys
smoothing gives (4 + 0.5)/(14 + 1) = 0.30. It froze this probability
before reading test keys. The single occupied bin on the 14 test answers
had observed frequency 4/14 and Brier score 0.204286. This pooled
intercept cannot distinguish cases or capture the subsystem differences.

### Isolation, cost and reproduction

The runner uses the existing macOS inference profile with the user homes
tree denied. It checks denied reads of the archive, private reference
module and runner, then launches two fresh workers per run with empty
environments. All 100 replay rankings matched. The test suite also
rejects duplicate selections, validation and test logs in training,
post-cutoff observations and test labels in calibration. Swapping a test
key changes the private labels while preserving the fitted probability and
frozen proposals. These controls cover this reviewed program only. Keep
all archive copies in protected locations. The host can still read labels
and owns the integrity of the projection and score ledger.

Run from the repository root on macOS with the locked uv environment.
Use a trusted macOS worker built from the indicated target, and a direct
private archive path below /private/tmp. The worker must run on the host
architecture. Do not mount the checkout in a worker.

```sh
PYTHONPATH=benchmarks uv run --no-sync python -B -m science.amarth_eval.timed "$ARCHIVE" "$WORKER" > "$OUTPUT"
diff -u benchmarks/science/amarth_eval/timed.jsonl "$OUTPUT"
```

Measured on macOS 26.6.2 arm64 with Python 3.13.15 and a direct rustc 1.99.0
debug build of worker 2ab34e6c, scorer e9336f5c. One complete sequential
run including verification, training, 200 launches, scoring and interpreter
startup took 21.35 s elapsed, 19.48 s user and 0.90 s system. The host
reported 49,364,992 bytes maximum RSS via /usr/bin/time -l. This single
measurement cannot characterize worker latency distributions or scaling.
The worker SHA-256 was
`06ae66592f23217ce2776e81147a415908f01545e3f5941afdc2facff6a64527`.
The aggregate file SHA-256 was
`4f2c97e67628fd71555cc9f04f45eb7b290262c605dafecd17cd1856cb1d2b4a`.
The last record separately commits the ordered predictions using compact
JSON and SHA-256.

## CausalRivers retrospective lag screen

The [aggregate results](river.jsonl) cover the five original
[smoke selections](../river_eval/README.md). Their [input, control and
prediction hashes](river.sha256) include exact matches for all 13 files
in the existing [manifest](../river_eval/smoke.sha256). The source is
[First_release](../rivers/lock.json), with the original German providers
and [attribution terms](../rivers/README.md). No station data or answer
graphs are included here.

The test-only [native worker](../../../platform/amarth/native/reasoning/lag_screen/main.rs)
uses the discovery request and session interfaces. PC-Stable must reject
these serial units. There is no independent-row CI fallback or assumed
causal sufficiency. A separate descriptive discovery method takes the
unchanged upstream six-hour series, differences each channel once and
screens the 27 source-target-lag combinations. At lags 1, 2 and 3, keep
absolute Pearson correlation at least 0.20. The cutoff was fixed before
grading. It is neither a significance level nor an estimated probability.
Any constant compared vector or malformed panel fails the fit. D1 checks
the 12-vertex temporal DAG with all reported lags and self-history intact.
For topology grading only, the coordinator unions over lags, removes self
links and orders rows by effect and columns by cause. The package supplies
no truth for physical lags. The upstream normalization and interpolation
can use future samples. This is retrospective screening only.

| Window | Selection | Six-hour rows | TP / FP / FN | Fixed F1 | Native AUROC | VAR(3) AUROC |
| --- | --- | ---: | --- | ---: | ---: | ---: |
| 0 | east:confounder_3:0 | unavailable | two absent channels | — | — | — |
| 1 | east:random_3:0 | 361 | 1 / 1 / 1 | 0.50 | 0.625 | 0.250 |
| 2 | flood:confounder_3:0 | 126 | 2 / 1 / 0 | 0.80 | 0.875 | 0.750 |
| 3 | flood:random_3:0 | 126 | 1 / 1 / 1 | 0.50 | 0.625 | 0.375 |
| 4 | east:random_3:68 | 126 | 1 / 1 / 1 | 0.50 | 0.625 | 0.750 |

Four of five windows were scorable for all methods. Across 24 ordered
non-self pairs there were five true positives, four false positives and
three misses. Fixed precision was 5/9, recall 5/8 and F1 10/17. Native
pooled and mean per-graph AUROC were both 0.6875. VAR pooled AUROC was
0.484375 and its mean per-graph AUROC was 0.53125. Null AUROC was 0.5.
Upstream Max F1 and Max Acc in the JSON are truth-optimized ceilings.
Binary screen scores have ties and continuous VAR scores need a different
operating interpretation. The small, graph-selected sample and overlapping
stations preclude a comparative performance claim.

The host verified identical provider keys and graph for matched windows
4 (2023) and 3 (2024 flood). On that one pair AUROC changed by zero for
the screen and −0.375 for VAR. Aggregate equality does not imply identical
lagged graphs, and one pair cannot establish robustness under shift.

### Reproduce the controlled run

Provide a private physical reference directory containing the pinned
archive and six upstream files specified by the [existing
adapter](../river_eval/reference.py). Keep the source immutable under a
single trusted owner for the run. The coordinator streams the archive hash
before preparation and grading. It avoids duplicating the archive.
Use a trusted macOS worker built from the lag_screen target and a locked
uv environment. The local script requires the source checkout because it
reuses the cohort projection and macOS policy directly.

```sh
python=$(uv run --offline --no-sync python -c 'import sys; print(sys.executable)')
bash benchmarks/science/amarth_eval/river.sh "$REFERENCE" "$FRESH_OUTPUT" "$WORKER" "$python" > "$REPORT"
diff -u benchmarks/science/amarth_eval/river.jsonl "$REPORT"
diff -u benchmarks/science/amarth_eval/river.sha256 "$FRESH_OUTPUT/frozen/SHA256SUMS"
```

Per-call sandboxes deny read and update probes on the archive, private
scorer, raw window and host runner. The private coordinator needs the
original graph to select station groups. Only the anonymous series enters
the native worker. Native replay is byte-compared before sealing the files,
and the coordinator opens scoring labels after sealing. Local permissions
cannot prevent the host from replacing a ledger. No production isolation
claim follows.

Two complete macOS 26.6.2 arm64 runs reproduced the same manifest and
report. The second used worker 489208ac and coordinator 09051f43, with
Rust 1.99.0, Python 3.13.15, NumPy 2.5.4, pandas 3.1.0, statsmodels 0.15.0
and scikit-learn 1.9.1. It took 19.12 seconds elapsed, 15.30 user and
1.41 system with 206,143,488 bytes maximum RSS reported by /usr/bin/time.
These whole-run measurements include source projection, control fits,
process startup, replay and scoring. They cannot establish latency
percentiles or scaling.

## Selective event calibration

Freeze `CalibrationRule` before truth access for each event and cohort.
The minimum answer fraction uses all eligible cases, including failures.
A nonzero answered set and a probability on every answer are mandatory.
Both conditional classification risk and conditional Brier score must
meet their respective ceilings. Report the full evaluation even if a rule
fails. This rule cannot by itself establish calibration across groups.

The synthetic check compares the gate against integer arithmetic on all
1,000 assignments of three binary labels and five worker choices per case.
The choices include failure, abstention and an answer missing a probability.
When probabilities are 1/4 and 3/4, the scaled squared-error sum equals
the answer count plus eight times the error count. The synthetic thresholds
are test fixtures. No retrospective acceptance decision was applied to
the measured causRCA or CausalRivers results.
