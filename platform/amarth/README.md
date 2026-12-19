# Amarth

Use [Causal investigations](../../docs/src/studio/causal-investigations.md)
to test explicit DAGs, investigate time series, run interventions and inspect
signed evidence. The opt-in study API separates identified contrasts from
candidate links produced by the legacy router.


[Automatic discovery](../vision/automatic-discovery.md) covers detector contracts, authorized evidence, investigation routing and temporal analysis with Amarth.

> "Behind that, there was something else at work, beyond any design of the ring
> maker. I can put it no plainer than by saying that Bilbo was meant to find the
> ring, and not by its maker. In which case you also were meant to have it. And
> that may be an encouraging thought."

The mountain represents the ultimate destination of a causal chain that began
thousands of years prior. Sauron chose to forge the Ring there because of the
mountain's innate power; therefore, by the laws of Middle-earth's spiritual
physics, the Ring was bound to that specific fire for its end.

## From evidence to a decision

Run the [reproducible examples](examples/README.md) with
`bazel test --config=remote //platform/amarth/examples:all`. Each example
checks a numerical result on synthetic data. The learning pipeline imports
the Pareto example and passes its actual simulation result into the decision
protocol. It uses no database, live execution or external credentials.

| Public entry point | Responsibility | Implementation |
| --- | --- | --- |
| `amarth.study.investigate` | Align evidence and evaluate supplied hypotheses | [Alignment and search](src/amarth/causal/) |
| `amarth.scenario.simulate` | Run admitted stages with paired uncertainty | [Simulator adapters](src/amarth/simulators/) |
| `amarth.optimization.optimize` | Search a finite grid and validate the finalist | [Experiment and ledger](src/amarth/search/) |
| `amarth.decision_memory.advance` | Record a decision, freeze a rule and evaluate fresh observations | [Forecasts and proposals](src/amarth/learning/) |

The host owns authorization and provenance. The search ledger checks the
consistency of a supplied checkpoint. Its digest alone grants no authority.
A proposed search order still requires explicit review.

## Time-windowed ESKG inference

Amarth accepts an immutable `ObservationWindow` containing scalar state values,
multiple dense embedding modalities, and existing ESKG relationships. All
evidence is aligned to the window's fixed bucket cadence. Dense vectors remain
packed during ingestion and are projected to a bounded number of PCA components
only when the numerical discovery matrix is assembled.

Temporal discovery delegates to Tigramite PCMCI. Amarth applies
Benjamini-Hochberg false-discovery-rate correction and emits one `CausalLink`
per directional dependency with:

- `confidence_score`, derived from corrected statistical confidence and
  cross-window stability;
- `lag_steps` and `time_lag_seconds`;
- effect size, p-value, q-value, discovery method, and ESKG node provenance;
- `supports_counterfactual`, indicating that the resulting graph is a DAG that
can be fitted as a DoWhy structural causal model.

For forward interventions and factual counterfactuals, `WhatIfSimulator`
fits a continuous, invertible additive-noise model to a caller-supplied DAG
and numerical observations. Each graph label must identify a column. Labels
of parents of the same node must be mutually orderable so DoWhy can use a
stable feature order. Fitting leaves the supplied graph untouched.
Counterfactuals recover observation-specific noise before applying the
intervention. Their interpretation depends on the supplied causal model and
its assumptions.

PCMCI is the only observational discovery algorithm in Amarth. The former
NOTEARS, DirectLiNGAM, and Peter-Clark adapters were removed because ESKG
inference is explicitly time-ordered. Static input must provide an existing
ontology or analytical `prior_graph`; Amarth will not invent directionality
when temporal evidence is absent.

Heterogeneous estimation uses EconML `LinearDML` with analytic inference,
bounded cross-fitting, single-threaded LightGBM learners, and at most 16 PCA
embedding components by default. DoWhy subset refutation is limited to five
refits instead of its default 100. PCMCI evaluates at most 32 variables, 16
windows, and five conditioning dimensions by default. These limits are
configurable when a larger offline budget is desired.

DoWhy confidence-interval bootstrapping is disabled by default because its
implicit simulation count is unsuitable for the online path. Call
`DowhyEstimator(confidence_interval_simulations=N)` to opt into an explicitly
bounded bootstrap.

## Example

```python
from datetime import UTC, datetime, timedelta

from amarth import AmarthRouter, Observation, ObservationWindow

start = datetime.now(UTC) - timedelta(minutes=10)
window = ObservationWindow(
    start=start,
    end=start + timedelta(minutes=10),
    bucket=timedelta(seconds=1),
    observations=(
        Observation(
            observation_id="vision-1",
            graph_node_id="event-face-1",
            observed_at=start,
            observation_type="FacialExpressionShift",
            scalar_values={"confidence": 0.94},
            embeddings={"facial_embedding": (0.1, 0.2, 0.3)},
        ),
    ),
)
result = AmarthRouter().analyze_observation_window(
    window,
    target_outcome="TextSentimentChange.sentiment",
)
```

## Reading a persisted partition in Vision

A native `causal` step can select one node of a prior inference report.
Set `ontology_required: true` and bind the step before publication. Add
the following parameters to the step alongside its GOL transfer, state and
derived symbol selectors. Replace the coordinates with the exact deployed
producer revision, run identifier and node key from the admitted report.
The alias defines the feature namespace.

```yaml
params:
  trigger: on_demand
  amarth_target_outcome: prior.trend
  lookback: 7d
  bucket: 1h
  partition_input:
    pipeline: previous_analysis
    revision: "<published revision>"
    step: estimate
    run_id: "<64 lowercase hexadecimal characters>"
    node: "<32 lowercase hexadecimal characters>"
    alias: prior
    tick_unit: s
```

With no explicit target the runner uses `partition:prior`. For a joint
analysis, supply an `entity:<id>` target and keep the alias distinct from
each observed state and modality. A scheduled or on-demand command still
needs its own live source admission. Gateway resolves the deployment's
selector before every cache lookup. Cache identity includes the selector and
the returned report. The observation retains the ESKG event ID for link
provenance. A missing or mismatched node fails the calculation.

Numeric and vector outputs use the logical observation time in the signed
report (`observed_ms`, the inference command's UTC time truncated to milliseconds).
This is independent of the SQL event ordering time and wall-clock completion. Structured fields use
names such as `prior.detail.values`. Labels and booleans are omitted.
For a forecast named `trend`, `prior.trend` contains point predictions and
`prior.trend.q0.5` contains the median when supplied. Lead one occurs at
`origin + step`. Ticks use the Unix epoch, with units `s`, `ms` or `ns`
and must map exactly to microseconds within the SDK's integer bounds.
Only elapsed leads in the slice at or after that logical time are used.
Use a bucket matching the forecast cadence to avoid averaging adjacent
leads. No usable points yields an empty slice. Temporal discovery needs
enough varying samples. A single scalar result cannot establish an effect,
and links between model predictions alone describe modeled dependencies.

### Measuring a discovery series

For detector outputs, pin a single finding across original runs of the
same deployment, step, series and node. Set `partition_input.previous_runs`
to the earlier signed run IDs in chronological order, oldest first, and
`run_id` to the final run. Use `prior.value` as the outcome for alias
`prior`. The available covariates are sample support and, when nonzero,
reference size.

Vision checks the discovery grid before consulting the causal cache.
The analysis requires at least 30 measured observations within the
window. The selector accepts up to 31 previous runs plus the current one.
Each bucket must contain exactly one observation with the same numeric
columns. A gap, a collision or a missing measurement rejects the analysis
before Amarth can interpolate, pad or average the series.

The UTC window ends at the occurrence time rounded down to the bucket
boundary. Both endpoints count. For 32 hourly runs exactly on the hour,
set `bucket: 1h`, `lookback: 31h` and end the analysis at the last measured
hour. A `32h` lookback would require 33 buckets. Earlier observations
outside the window do not count toward the minimum. The standalone
projection API can still inspect a shorter history without temporal search.
