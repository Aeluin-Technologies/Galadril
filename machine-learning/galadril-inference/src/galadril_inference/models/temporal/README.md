# Partition forecasts with TimesFM

The installed class
`galadril_inference.models.temporal.partition.PartitionTimesFM`, version
`2.5.0`, uses a CPU ONNX session. The legacy `timesfm_forecast` endpoint
retains its own API and artifact identity.

## Artifact and execution

On first use the normal inference loader fetches [the Apache-2.0 ONNX
export](https://huggingface.co/pdufour/timesfm-2.5-200m-transformers-onnx/tree/8f5747e6dfc3256886db81fa65c62c5975b88707)
of [Google TimesFM 2.5](https://huggingface.co/google/timesfm-2.5-200m-transformers).
The installer verifies the 1,001,713,626-byte graph against SHA-256
`4d6b58f3d21f6ffa1171f230d0b8001028d218e9b976bd60b3d7043b4033a751`
before publication and on load. Pin a new model version if the graph or
preprocessing changes. In disconnected deployments provision the exact
`model.onnx` under the model name and version through the artifact store.
No series is sent to the model host. Configure
`GALADRIL_ONNX_INTRA_OP_THREADS` to fit the worker's CPU reservation.

Example inference step parameters for an admitted row with fields
`series`, `year` and `reading`:

```yaml
model: galadril_inference.models.temporal.partition.PartitionTimesFM
ontology_required: true
params:
  gol_symbol_key: observations::Reading
  gol_transfer_symbol_key: observations::ForecastReport
  partition:
    version: "2.5.0"
    axes: [{kind: category, field: series}]
    features: [reading]
    forecast: {tick: year, step: 1, horizon: 8}
    budget: 8
```

Each node groups simultaneous readings by integer tick, averages them
arithmetically, and orders the means. Use one numeric feature on a common
scale. At least 32 distinct evenly spaced periods are required at every
evaluated node. Missing periods and irregular spacing abort the run.
A parent predicts its series of means independently, so child quantiles
are never added. The maximum node count is 16. The graph processes one
series at a time because its positivity check can couple batch elements.
The aggregate is the root forecast. The requested horizon is 1–128 steps,
starting one step beyond the last observed tick at that node.

The estimate contains `forecast`, `weights_sha256` and
`rearranged_horizons`. The point curve uses the graph's
`mean_predictions` output. The nine quantile curves use channels 1–9
of `full_predictions`. If these cross, the adapter sorts the nine predicted
values at that lead time and reports the number of such lead times.
Heterogeneity is the temporal population standard deviation of the input
means. The uncertainty diagnostic is the mean predicted p90–p10 width.
These are **marginal predictive quantiles** with no calibrated coverage
guarantee or simultaneous trajectory interpretation.

## Verify the published weights

Use the repository's authenticated network-enabled BuildBuddy configuration:

```sh
bazel test --config=ci --config=ci-push --nostamp --nocache_test_results \
  --test_output=all \
  //machine-learning/galadril-inference/tests/models:test_partition_timesfm \
  //machine-learning/galadril-inference/tests/models:test_partition_timesfm_live
```

The explicit live test downloads a [pinned series of yearly sunspot
counts](https://github.com/statsmodels/statsmodels/blob/v0.14.4/statsmodels/datasets/sunspots/sunspots.csv)
and the real graph. At cutoffs 1992 and 2000, only observations through
the cutoff reach the model. The next eight values score the root point
and quantiles against held-out data. The test compares persistence MAE,
reports pinball loss and empirical interval coverage, and confirms that
a pre-1900 partition can be reused after appending observations.
These two origins check execution and alignment. The data may overlap
pretraining and cannot establish generalization or calibration.

[BuildBuddy CPU execution](https://app.buildbuddy.io/invocation/21e5f7fb-f4a0-44d2-80ec-228728050f8c)
loaded and verified the model in 52.26 s. The export requires a batch
of two. The adapter duplicates the same series and keeps the first result,
so an unrelated series cannot change its forecast.

| Last year | Seconds | Reused nodes / 3 | Point MAE | Persistence MAE | Mean pinball loss | p10–p90 hits |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1992 | 16.72 | 0 | 12.76 | 49.46 | 4.77 | 8/8 |
| 2000 | 10.51 | 1 | 11.89 | 72.79 | 5.66 | 7/8 |

These are single observations on one remote executor, including grouping
and reduction after bootstrap. They do not measure pipeline latency or
isolate the effect of reuse from warm-up.

The [interservice test](https://app.buildbuddy.io/invocation/6d12d8bc-6754-43e4-aa6c-e36e5dacb36a)
stages the pinned graph in the artifact store and deploys a pipeline through
Registry. A cold Vision worker loads the graph and processes the first 301
values. The test reads the signed ESKG report over Gateway, checks the graph
digest, three nodes, eight leads and nine quantile curves, and verifies that
a second principal cannot retrieve it. Scoring the returned aggregate for
2001–2008 reproduced the 11.89 MAE above. The full scenario took 635 s,
including container startup, downloads, publication and teardown.
