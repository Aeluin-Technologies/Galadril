# Held-out diagnostics

These functions run on the private scoring side, after predictions have
been frozen. Pass only evaluator-authorized truth. Official dataset
protocols and their own implementations take precedence for comparisons
to published numbers. Keep these diagnostics in a separate report column.

## Conventions

* `graph(truth, predicted)` takes directed edges on the same predeclared
  node universe, including self-loops if present. Reject repeated exact
  triples. Topology collapses delays, while temporal matching requires
  exact lag in samples. A wrong lag on a correctly oriented edge adds
  one temporal false positive and one temporal false negative. Topological
  SHD counts a reversal once, deleting two reciprocal arcs twice. Delay
  MAE is conditional on a common directed pair with exactly one delay
  each. Always report the match count. For static truth, report only
  topology and SHD. An unknown delay must never be treated as lag zero.
* `identity(truth, predicted)` takes complete maps of observation IDs to
  opaque cluster IDs. Pair precision and recall count unordered pairs of
  distinct observations assigned to the same cluster. The contingency
  table counts pairs in linear space without constructing every pair.
  Empty labels are invalid. Undefined rates are null, including F1 when
  neither side has positive pairs. These conventions also apply to graph
  rates.
* `ranking(truth, predicted, k)` requires one or more distinct reference
  causes and a strict ranked list per incident. Register a deterministic
  tie policy before prediction. A missed incident contributes zero to
  hit@k, reciprocal rank@k and recall@k. Average these per incident
  within each protocol. Report abstentions and failed runs separately.
* `forecast(truth, predicted)` requires nonempty finite sequences aligned
  by forecast origin. Score each channel, horizon and shift slice
  separately in original units. The caller must enforce availability
  at the origin and document any missing-data policy before prediction.
  Optional `lower`, `upper` and nominal `coverage` must be supplied
  together. Coverage includes endpoints. The signed gap equals empirical
  minus nominal. Report mean width alongside coverage. Only evaluate
  predictive bounds, leaving calibration absent for point-only methods.
  `pinball(truth, predicted, quantile)` weights underprediction by the
  declared quantile and overprediction by its complement.
* `paired(truth, candidate, seed=...)` takes two maps of the same
  predeclared independent block IDs to scalar reference and candidate
  scores. Positive differences indicate a larger candidate score.
  Resample whole paired blocks uniformly with replacement using sorted IDs,
  the supplied seed and Python 3.13 Random. The central 95% percentile
  interval uses inclusive linear interpolation. Default draws are 2,000,
  with at least two blocks, 100–100,000 draws and at most ten million
  selections. One block can be an independent basin or failure scenario.
  Overlapping windows, adjacent time points and nested subgraphs generally
  cannot serve as independent blocks. Report small-sample limitations and
  avoid significance claims or pooling incompatible protocols.

Run `bazel test //benchmarks/science/metrics:metrics_test` for the diagnostic
checks, including all 256 pairs of directed two-node graphs and 256
pairs of two-label assignments on four observations. These checks use
synthetic oracles and do not establish benchmark scores.
