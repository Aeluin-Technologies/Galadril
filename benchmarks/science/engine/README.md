# Host-side methods

Run `bazel test //benchmarks/science/engine:engine_test` in the pinned
environment. The test invokes the real discovery library and has no access to
the study archives. Its seeded synthetic mechanisms test code behavior only.
Use a fresh worker per tenant and split. Only pass the approved observation
projection. The caller must enforce record and scenario splits, holdout
cutoffs and the admissible graph before calling a method. These functions
accept neither a dataset path nor a scoring interface.

## Capability audit

| Entry point | What it evaluates | Qualification boundary |
| --- | --- | --- |
| `discover(rows, max_lag)` | [Amarth PcmciDiscoverer](../../../platform/amarth/src/amarth/discovery/pcmci.py) and Tigramite on one fixed-cadence window | Offline library behavior. No router stability aggregation, LI-ESKG identity resolution, live authority or end-to-end timings. |
| `rank_causes(training, incident, edges)` | Benchmark regression diagnostic conditional on a supplied graph | [Amarth structural fits](../../../platform/amarth/src/amarth/structural.py) and [intervention simulation](../../../platform/amarth/src/amarth/simulation.py) do not provide this fault ranking. |
| `forecast(training, channel, horizon, order=0)` | Benchmark persistence or recursive autoregression | [ConditionalForecast](../../../platform/amarth/src/amarth/simulators/forecast.py) replays an existing curve. [Decision forecasts](../../../platform/amarth/src/amarth/learning/forecasts.py) bind scenario outcomes. Neither learns a river forecast from raw samples. |

All methods require finite, complete rows with stable aliases, contiguous
indices and strictly increasing regular timestamps. Decimal coordinates
represent sample-clock units, calendar coordinates use ISO dates or datetimes
with uniform offset. The upstream transformation owns unit choices and
sampling. A numeric clock and a calendar clock cannot be paired. Windows are
limited to 100,000 rows and 32 channels. An inadmissible window raises an
error and counts as a failed evaluation. Never replace that failure with an
empty graph or a predicted zero.

## Discovery

Supply 2–32 varying channels, lag 1–64 and at least
`max(32, 3 * max_lag + 1)` rows. The adapter uses the class defaults
of analytic partial correlation, PC alpha 0.2, MCI alpha 0.05, minimum
absolute effect 0.05 and conditioning dimension 5. Amarth applies BH
correction, excludes self-links and returns at most one lag per ordered
pair. Edge delays count samples. Multiply by cadence only with known
physical units. This estimator assumes approximately stationary dynamics
and measures linear dependence. Contemporaneous effects, omitted common
causes, shifts, resampling and aggregation can invalidate a causal
interpretation. Cycles across time are allowed. A binary adjacency omits
confidence and cannot reproduce the ranking of a continuous predictor.
Use the private official scorer on frozen predictions for any comparison.

## Independent diagnostic

Use a healthy training record with at least 32 samples and an independent
incident prefix through the decision instant, with the same channels and
cadence. Neither history is carried across a boundary. For expert diagnosis
only, supply the reviewed directed graph with lags in samples. For blind
diagnosis use only the frozen result of `discover(training, max_lag)`.
Run the scorer separately. Do not select or rename channels from held-out
fault labels. Each channel has an intercept and up to 32 lagged or
contemporaneous parents. All equations drop the same initial maximum lag.
OLS uses a relative singular-value cutoff of 1e-10. Rank descending by
incident residual RMS divided by training residual RMS, breaking ties by
alias. Reject rank deficiency and training scales at most 1e-10 times
the largest absolute training response. Duplicated, unavailable or constant
channels can therefore make a trial ineligible. A large residual identifies
a changed conditional relationship. It does not establish a fault cause.

## Independent forecast

Freeze a single prefix per rolling origin. Order zero repeats the last value.
Orders 1–64 fit OLS with intercept and at least `2 * order + 2` rows.
Predictions feed back recursively for 1–4096 future samples. Evaluate each
horizon separately against privately retained targets. Report missing
training support and divergence. These point methods produce no interval
or probability, so interval coverage and probability calibration are
inapplicable.

## Bounded replay check

For the verified causRCA 1.0.0 training record
`real_op/dataset_real_op_28610.csv`, the following host check produced 524
held samples and one link from x73 to x72 at lag 1. This is a pipeline
sanity check without graph labels. No claim about diagnostic accuracy,
hydrological transfer or production service quality follows.

```python
from science.causrca import observations, regularize
from science.engine import discover

events = observations(source, "real_op/dataset_real_op_28610.csv")
samples = tuple(regularize(events, ("x72", "x73", "x74"), step_ms=1000))
print(len(samples), discover(samples[:256], max_lag=3))
```

Here `source` is the verified archive path in the preparation process. For
scored runs transmit only the prepared rows to the separate method worker.

## Isolated prediction worker

Build `//benchmarks/science/engine:run`. Start a fresh executable per
tenant, split and role under an external supervisor with resource limits,
no network, no dataset or evaluator mount and no credentials. Host-side
stdin/stdout separation alone provides no process sandbox. Keep stderr
separate. Each request is a single UTF-8 JSON line with the following
required fields in addition to `seed` (0 through 4294967295) and `rows`
(array of [Observation](../../CONTRACT.md) objects with pairs as arrays).
The worker reseeds Python and NumPy for each case. The coordinating ledger
binds each ordered response to its input, clock, preprocessing and seed.

| task | Additional keys | Response |
| --- | --- | --- |
| discovery | max_lag | edges |
| forecast | channel, horizon, order | points |
| expert | incident, edges | ranking |
| autonomous | incident, max_lag | ranking |

An incident is another row array ending at the diagnosis cutoff. An edge
has source, target and lag. Blind modes reject reference fields. A malformed
case produces `{"error":"invalid_case"}` and processing continues. Limit
each stream to 128 requests and each line to 16 MiB excluding LF. Exceeding
either budget terminates with exit code 2. Reject a partial stream or a
nonzero exit and retain all failures when summarizing valid streams.
