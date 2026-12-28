# Frozen host study

This pilot measures scientific methods on isolated, projected observations.
The [operational run](../../../tests/e2e/scientific/README.md) instead uses
real receipt-time buckets. Do not combine these scores with service latencies.

## Reproduce

Use the repository's locked Python 3.13 environment on macOS, with
`sandbox-exec`, a private new output directory and all private data under
`/private/tmp`. Keep the evaluator, raw archives and previous results outside
the Python environment and Amarth tree. Run the following commands from the repository root.

```sh
umask 077
export PYTHONPATH="$PWD/benchmarks"
root=$(mktemp -d /private/tmp/galadril-study.XXXXXXXX)
cache="$root/cache"
machine=$(uv run --offline --no-sync python -m science.pilot.release fetch causrca "$cache")
river=$(uv run --offline --no-sync python -m science.pilot.release fetch rivers "$cache")
git clone https://github.com/CausalRivers/causalrivers.git "$root/reference"
git -C "$root/reference" checkout --detach a30154fbb9a2e03bae133c643d7e978df63b3766
cp "$cache/$river" "$root/reference/product.zip"
bash benchmarks/science/river_eval/smoke.sh "$root/reference" "$root/cohort" "$cache/$river"
bash benchmarks/science/pilot/study.sh "$cache" "$root/cohort" "$root/run"
for file in SHA256SUMS discovery.json expert.json autonomous.json river.json forecast.json; do
  diff -u "benchmarks/science/pilot/results/$file" "$root/run/$file"
done
bash benchmarks/science/causrca_eval/official.sh "$cache/$machine" > "$root/reference.jsonl"
diff -u benchmarks/science/causrca_eval/baseline.jsonl "$root/reference.jsonl"
for key in coolant probe; do
  jq -c --arg key "$key" '.[]|select(.key==$key)|{channels,edges:[.edges[]|[.source,.target]]}' \
      "$root/run/discovery.json" |
    bash benchmarks/science/causrca_eval/official.sh "$cache/$machine" --graph > "$root/$key.json"
  diff -u "benchmarks/science/pilot/results/gcastle-$key.json" "$root/$key.json"
done
```

The cache fetches use HTTPS independently of uv's offline setting. Recheck
the [river reference](../river_eval/README.md) and [machine reference](../causrca_eval/README.md)
before changing pins. The coordinator validates the cohort manifest, requests
one method role per process and hashes exact JSON lines, including their LF
in the stream manifest. The per-request digest omits that LF. The process sees
only observations, seed 15876410, allowed method parameters and, for expert
diagnosis only, the induced graph. It runs with a clean environment, restricted
reads, disposable scratch and no network. A probe must fail opening private
inputs. The harness freezes all outputs before grading and recomputes requests
to reject swaps. This protection assumes a trusted operator, OS and runtime.
Keep copies of the archives out of all readable paths. File modes cannot
protect against the owner substituting a manifest. Compare the independently
versioned [digests](results/SHA256SUMS). Three runs agreed byte-for-byte on the
recorded host. The last run also reproduced the 13 frozen CausalRivers
projection, preprocessing and VAR hashes independently. Floating-point libraries can change the last digits elsewhere.

## Machine discovery

The [predeclared panels](../causrca/README.md) use the first 1,024 complete
250 ms grid samples of real_op 31410, with causal forward hold. Amarth
PCMCI used lags 1–3. The private grader collapsed lag into directed edge
presence. These induced panels differ from a full upstream leaderboard run.

| Panel | Channels | TP / FP / FN | F1 | Directed SHD | gCastle SHD |
| --- | ---: | --- | ---: | ---: | ---: |
| Coolant | 5 | 1 / 1 / 1 | 0.500 | 2 | 2 |
| Hydraulics | 4 | 0 / 2 / 0 | 0 | 2 | undefined |
| Probe | 9 | 4 / 32 / 5 | 0.178 | 36 | 20 |

The hydraulic induced reference has no edges. Recall is undefined and the
official adapter refuses that case. The [directed count](results/discovery.json)
and [gCastle](results/gcastle-probe.json) differ on reciprocal predictions.
gCastle treats these as undirected, even yielding FPR 1.0741 on the probe.
Preserve that value for reproducibility and avoid interpreting it as a
probability. Raw publication delays and shared machine cycles constrain any
physical interpretation.

## Diagnosis

[Official reference](../causrca_eval/baseline.jsonl) Prec@1 and MAP@3 on
the supplementary held-out scenarios follow. All 100 upstream cases were
also scored separately. Two autonomous comparisons diverged from published
aggregates, detailed in the [reproduction report](../causrca_eval/README.md).

| Held-out scenario | Runs | Time recency Prec@1 / MAP@3 | Expert causal priority Prec@1 / MAP@3 |
| --- | ---: | --- | --- |
| Coolant 35 | 6 | 0 / 0.333 | 0.833 / 0.972 |
| Hydraulics 20 | 3 | 0 / 0.167 | 0.667 / 0.750 |
| Probe 7 | 5 | 0 / 0 | 0 / 0.133 |

Separate residual regressions used the healthy prefix and last 80 grid
points through diagnosis. The [expert](results/expert.json) and
[autonomous](results/autonomous.json) trials produced **0 rankings out of
14 each**. All coolant windows lack x7, x11, x13 and x36. All hydraulic windows
lack x24, x29, x30 and x31, also x23 on run 2. On the five probe runs, the
expert fit had an unidentifiable residual scale. The autonomous fit using
Amarth-discovered parents had a rank-deficient design. Retain all failures.
The residual ranking is a benchmark method. No claim follows about an
Amarth root-cause API. A preliminary run used only discovery channels for
ranking and stopped at the last change. Review rejected that protocol. For
coolant run 5 it ended at 181.75 s instead of 182.75 s at a decision time of
182.869 s. Those preliminary rankings are excluded from the reported study.

## River discovery and forecasts

[Blind estimates](results/river.json) used official preprocessing refitted
on each prefix of 1,536, 3,072 and up to 8,640 raw rows, retaining the actual
3,010-row flood and matched series. The [official VAR](../river_eval/README.md)
and [geography-only](../geography/README.md) controls use different information.
All AUROCs use the upstream scorer, with the six off-diagonal directed
candidates per graph. The F1 and SHD columns use the frozen final binary graph.

| Selection | Six-hour rows | Blind AUROC in order | Final F1 | Final SHD | VAR AUROC | XY AUROC |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| east:confounder_3:0 | unavailable | — | — | — | — | 0.25 |
| east:random_3:0 | 65, 129, 361 | 0.375, 0.750, 0.750 | 0.667 | 1 | 0.250 | 0.50 |
| flood:confounder_3:0 | 65, 126 | 0.750, 0.750 | 0.667 | 2 | 0.750 | 0.25 |
| flood:random_3:0 | 65, 126 | 0.250, 0.500 | 0.500 | 4 | 0.375 | 0.75 |
| east:random_3:68 | 65, 126 | 0.750, 0.625 | 0.500 | 2 | 0.750 | 0.75 |

The matched flood triple went from two predicted edges to all six, with
the same F1. The [five-year audit](../rivers/README.md) documents the shift
and gaps. Estimated lags cover 6, 12 and 18 hours. Static graph labels cannot
verify travel time. The official scorer's maximum F1 threshold can disagree
with its reported score. The first 65-row East random graph has a single
false prediction at threshold 1, giving F1 zero while the scorer reports
maximum F1 0.5 and threshold 1. Its argmax includes NaN where the maximum
ignores NaN. No decision uses those test-optimized thresholds.

[Forecast results](results/forecast.json) use a single fixed origin per
series, the preceding 128 raw samples and the next four 15-minute intervals.
With no interpolation or test-time tuning, ten of fifteen station windows
supported both point baselines. All three are withheld on the East confounder
with two absent stations. Both flood x1 windows have gaps. Persistence has
lower MAE in nine of ten paired windows. On the matched East x0, AR(3)
has MAE 0.01243 versus 0.01250. Flood random x2 changes the scale of error,
with 0.606 for persistence and 0.712 for AR(3). See the ledger for per-channel
RMSE and absolute errors. Do not pool incompatible units. No probabilistic
forecast was produced, so calibration is unavailable. These short overlapping
windows cannot establish generalization or a ranking across basins.

## Linux replay of the five frozen pilot roles

From a BuildBuddy Linux runner on the historical source tree use

```sh
bazel test --config=ci --config=ci-test --nocache_test_results \
  --spawn_strategy=remote --strategy=Genrule=remote --strategy=TestRunner=remote \
  --noremote_local_fallback --keep_going \
  //benchmarks/science/pilot:ledger_test //benchmarks/science/pilot:linux_replay
```

The two locked public archives and six pinned CausalRivers method and
scorer files require HTTPS in three dedicated fetch actions. All other
stages request network-disabled Firecracker workers. Each predictor's only
data input is one prepared stream. Raw archives, the grader, other methods'
streams and historical outputs stay outside its action. This isolation
depends on separate remote execution roots. Do not execute locally.
Each grade recomputes its trial inputs, verifies the complete prediction
stream and retains missing inputs and refused fits.

The final test checks all 13 river projection, preprocessing and VAR hashes,
ten request and response stream hashes and all five graded JSON archives
byte-for-byte. The graded reports remain in the test outputs on mismatch.
An earlier failed integrity check can withhold the downstream reports.
A difference in BLAS output still fails exact reproduction. No adjustment
of the stored reference is allowed. Use a fresh action cache namespace or
disable remote cache reads for an independent cold rerun. The upstream
causRCA reference controls are a separate comparison.

Add `//benchmarks/science/pilot:upstream_replay` for both gCastle reports
and the 12 aggregate ranking records over all cases and test subsets.
The same reviewed source slices as `causrca_eval/official.sh` run with
the locked repository Python dependencies. One more public network action
downloads the pinned definitions from GitHub and gCastle 1.0.4 from PyPI.
Private projection writes anonymous prefix CSVs for 18 separate model
actions (two modes, three systems, three splits). Only the expert mode
receives the prior graph. The grader alone combines rankings, private
truth and published metrics. Exact reproduction includes the historical
published mismatches. It cannot resolve their cause.

On divergence, the comparison reports panel names, counts, F1, directed
SHD, VAR AUROC, reference metric changes and maximum absolute changes in
forecast MAE and RMSE across identically bound requests. These comparisons
do not sanitize third-party logs or exception text. Use only the pinned
public inputs and reviewed workers here. A worker can read the entire
stream for its role, including longer prefixes. The requested network and
VM properties alone cannot attest isolation. The two observed digest manifests
and all graded reports remain in the private test output directory.
Retain these artifacts under their original access policy. A small
metric difference never changes the verdict on byte equality.

Each frozen VAR matrix is also graded with the historical upstream scorer
in a separate private action. Match its response digest to the actual matrix
and compare AUROC to the four published pilot values in window order.
Identical ranks may coexist with changed coefficient bytes. Neither check
substitutes for the other.

## Replication record on the historical pilot branch

The [graded replay](https://app.buildbuddy.io/invocation/4314c41c-4047-4c7e-ac4f-a016646c09f7)
on `7904f9301a47ebc110694d57f3c6b9c5dd62758d` passed nine targets and
failed `linux_replay` and `upstream_replay`. The two Linux runs below test
repeatability of selected predictions on the same source. They cannot
override the failed comparisons or qualify a later investigation engine.

* [First run](https://app.buildbuddy.io/invocation/9f032816-02d1-442d-a695-500c3b014597)
  and [Bazel build](https://app.buildbuddy.io/invocation/a909ce5b-9661-4efd-98c0-2f0d62390102).
* [Second run](https://app.buildbuddy.io/invocation/79a7197a-37d1-4387-aec4-ce5a7971db62)
  and [Bazel build](https://app.buildbuddy.io/invocation/a9904009-8984-497b-9e70-c4e7c93a7fae).

Both runners checked tree `b2105dd9c67fdab6bf87469276a9b1c5f1168dc3`.
Each used a fresh Bazel output base and the following command on BuildBuddy
Linux only. Record the signed commit and tree as build metadata. Use a
private path for the execution log. Retain only the action label, executor,
cache status, duration and output digest for this comparison.

```bash
bazel --output_base="$private_dir/base" build --config=ci --config=ci-test \
  --noannounce_rc --compilation_mode=fastbuild --nostamp \
  --noremote_local_fallback --spawn_strategy=remote --strategy=Genrule=remote \
  --modify_execution_info='^Genrule$=+no-cache' --remote_download_toplevel \
  --execution_log_json_file="$private_dir/log.json" \
  --build_metadata=COMMIT_SHA=7904f9301a47ebc110694d57f3c6b9c5dd62758d \
  --build_metadata=SOURCE_TREE=b2105dd9c67fdab6bf87469276a9b1c5f1168dc3 \
  //benchmarks/science/pilot:{predict_discovery,predict_forecast,predict_river,var_1,var_2,var_3,var_4,official_prediction_0,official_prediction_1,official_prediction_2,official_prediction_3,official_prediction_4,official_prediction_5}
```

The [paired digests](replay-7904f9301.tsv) cover exactly 13 distinct
successful remote Genrule executions per build. Every selected spawn had a
cache miss. All 13 matched across runs. Only seven have comparable historic
stream digests. The river stream matched, while the industrial discovery
stream, forecast stream and four VAR matrices differed. Six individual
upstream batches lack historical digests. The published aggregates cannot
stand in for their individual bytes.

In the graded run, Probe changed from 4/32/5 to 6/38/3 true positives,
false positives and misses. F1 rose from 0.178 to 0.226 while directed SHD
increased from 36 to 40. The separate gCastle convention changed SHD from
20 to 19. Its TPR and FPR both reached 1.2222 and cannot be interpreted as
probabilities. The autonomous upstream aggregates in rows 0 and 2 returned
to the published CSV values, including row 0 precision at one changing
from 0.08 to 0.04 and row 2 MAP at three from 0.17954 to 0.18360. Both
historical byte discrepancies remain recorded.

Both timed localization modes returned no ranking
in 14 attempts each. For the 20 comparable forecasts the largest absolute
MAE difference was below 8e-14. Five incomplete-input records cover one
three-station panel for two methods and four individual missing results.
Both methods were measurable on 10 of 15 station windows.
The four VAR AUROCs were unchanged. Hardware, numerical libraries and
ordering remain potential explanations. Two executions sharing a platform
cannot isolate them. The 11 CPUs reported by the controllers also preclude
a claim against the eight-vCPU performance profile.
