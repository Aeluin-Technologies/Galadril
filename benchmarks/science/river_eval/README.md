# CausalRivers private evaluator

Use the [upstream checkout at a30154f](https://github.com/CausalRivers/causalrivers/tree/a30154fbb9a2e03bae133c643d7e978df63b3766).
The adapter verifies each used source and configuration by SHA-256 against
[the reviewed files](reference.py) before loading a private copy. Only
`standard_preprocessing`, `remove_trailing_nans`, `var_baseline` and
`score` are invoked. The upstream pickle path is never used. Run outside
the checkout, from the Galadril workspace, with the three reviewed Python
files and the three YAML files mounted read-only at `$REFERENCE`. Never
mount a data archive, truth or the evaluator outputs into the model job.
The CLI reads one JSON document of up to 128 MiB from stdin. Each command
below runs in its own job. Files are shown at the transfer boundary.

```sh
export PYTHONPATH=benchmarks
uv run --no-sync python -m science.river_eval.cli preprocess "$REFERENCE" < window.json > regular.json
uv run --no-sync python -m science.river_eval.cli var "$REFERENCE" < window.json > frozen.json
uv run --no-sync python -m science.river_eval.cli score "$REFERENCE" < private-batch.json > scores.json
```

The Bazel executable is `//benchmarks/science/river_eval:cli`. Supply an
absolute path to the reference directory without parent steps or links.
Reviewed source and configuration files must be regular files of at most
65,536 bytes. The coordinator stages a private copy of the 133,228,548-byte
archive under the process temporary directory and verifies its SHA-256
before reading any ZIP entry. Keep that temporary location private to the
coordinator and outside the model sandbox.

The private coordinator owns process and
storage isolation. A Python API call in a shared interpreter provides no
isolation. Predictions and label matrices must share the same alias order
and sample order. Record the window digest, split and station ordering in
the private ledger before computing predictions. Seal predictions before
forming the scoring batch.

* `window.json` carries exactly `timestamps` (ordered naive ISO strings) and
  `values` (rows of finite measurements or null, each with 2–64 stations).
  Project only the selected recording and split. The discovery protocol
  rounds to six hours, averages groups, scales by column minimum and range,
  interpolates, then trims the ends to complete rows. It can use later
  observations in the window. Never reuse this normalization for
  forecasting or across training and test boundaries. The preprocessing
  job returns the same shape. The VAR job takes the original window and
  performs this preprocessing once.
* `frozen.json` contains a single `predictions` matrix. VAR(3) uses maximum
  absolute coefficients over the three lags. The upstream fallback on
  failed fits produces zeros. This adapter records an explicit failure
  instead, so a failed fit cannot be scored as an empty prediction.
* `private-batch.json` contains `predictions` and `labels`, each an array
  of square matrices, one per official subgraph. Rows are effects and
  columns are causes. Exclude self-labels. The official scorer removes
  both diagonals. Submit binary Amarth summary graphs in a separate call
  on the same labels. Binary scores have many ties. AUROC measures a
  different operating regime from a continuous confidence sweep.
* Use the scorer's pooled and mean per-graph metrics separately. Max F1
  and Max Acc optimize thresholds on truth and are descriptive ceilings.
  Keep them separate from a fixed operating point or a validation-only
  threshold. Lag, identity, forecast and calibration need independent
  evidence. The scorer drops single-class graphs from per-graph means.
  The adapter rejects those batches explicitly. It also refuses negative
  scores, values above 1e100 and unsafe threshold grids (including a
  nonzero spread below 1% of the maximum). This bounds the upstream
  allocation proportional to maximum divided by spread. Report excluded
  inputs and failures in the run ledger. Preserve the same cohort for
  every comparison.

All outputs are host-side discovery evidence. A subgraph smoke run does
not reproduce the entire upstream experiment suite or qualify a deployed
tenant.

## Host qualification

The local [macOS runner](smoke.sh) uses a separate [sandbox](worker.sb)
for every preprocessing and VAR call. Workers start from empty environments
with one disposable scratch directory each. They read the reviewed method
files, Python runtime and virtual environment. The coordinator opens their
input and output streams. The sandbox blocks networking and other filesystem
writes, and blocks reading file contents under the checkout, evidence
directory, user homes, mounted volumes and temporary roots outside those
exceptions. The scoring implementation is added only after predictions
are frozen. File metadata and system locations remain visible. Use a
trusted host and keep all data copies under the protected roots. This
exercise does not demonstrate Galadril tenant isolation.

Negative controls require denied read and update opens on the upstream
archive, a distinct byte-identical copy, a frozen sentinel and the
private scoring module. The third argument can point to the existing
content-addressed cache copy. Omitting it creates a duplicate in the
protected output directory. In the qualification run we used the
cache copy whose name matches the [archive digest](../rivers/lock.json).

Place [First_release](../rivers/lock.json) `product.zip` at the private
checkout root alongside `tools/` and `config/`. Use fresh output outside
the checkout. With the locked uv environment, from the repository root:

```sh
bash benchmarks/science/river_eval/smoke.sh "$REFERENCE" "$OUTPUT" "$CACHE_COPY"
manifest="$PWD/benchmarks/science/river_eval/smoke.sha256"
(cd "$OUTPUT/frozen" && shasum -a 256 -c "$manifest")
```

[The reference hashes](smoke.sha256) include the terminal newline. The
scorer's `input_sha256` hashes canonical Pydantic JSON before the CLI adds
that newline. The script seals all input projections, transformed windows
and results with read-only permissions and a local SHA-256 manifest before
invoking the scorer. File permissions do not prevent the owner from
replacing the local ledger. Retain the independent manifest for comparison.
Last-bit differences are possible across BLAS implementations.

These results use Python 3.13, NumPy 2.5.4, pandas 3.1.0, statsmodels 0.15.0
and scikit-learn 1.9.1 on macOS. The first four windows select the first
lexicographically ordered station triple in each family, capped at 8,640
raw rows. The last window is an additional exploratory matched comparison.
Each score covers six directed candidates with two true edges. Null AUROC
and max F1 are both 0.5. Null maximum accuracy is 2/3.

| Window | Selection | Raw rows | Six-hour rows | AUROC | Max F1 | Max accuracy |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 0 | east:confounder_3:0 | 8640 | unavailable | — | — | — |
| 1 | east:random_3:0 | 8640 | 361 | 0.250 | 0.571 | 0.667 |
| 2 | flood:confounder_3:0 | 3010 | 126 | 0.750 | 0.800 | 0.833 |
| 3 | flood:random_3:0 | 3010 | 126 | 0.375 | 0.500 | 0.667 |
| 4 | east:random_3:68 | 3010 | 126 | 0.750 | 0.667 | 0.833 |

Both x0 and x1 are entirely absent from window 0 in January–March 2019.
Refusing a fit preserves that counterexample. Windows 3 and 4 cover stations
59, 176 and 257 from September 9 at midnight to October 10 at 08:15 in
2024 and 2023 respectively. Raw channel medians, ignoring missing cells,
changed from (0.022, 103, 0.095) to (0.53, 503, 1.14) in source units.
The flood series has six missing x1 readings versus none in the matched
window. VAR ranks edges less successfully in this one flood comparison.
A single graph cannot identify the cause of the change, establish a
population effect or support a leaderboard comparison.
