# Partition forecasts, crossed dimensions and replay

The [pipeline guide](../../platform/vision/partition-inference.md) covers the
existing source, authorization and publication flow. Extend the inference
step's `params.partition` object as follows. Use fields of the actual
admitted GOL symbol. The illustrated projection has a numeric `reading`,
integer `tick` and two categorical properties.

```yaml
version: "2.5.0"
features: [reading]
axes:
  - {kind: hierarchy, field: region}
  - {kind: hierarchy, field: channel}
crossed: true
forecast: {tick: tick, step: 3600, horizon: 8}
budget: 16
```

With epoch seconds this requests eight hourly predictions. The tick field is
included in the projection and in each work item's rows without changing the
ordered model features. Timestamps must be integer ticks. The origin is the
last observed tick **within that node**. Lead `i` has timestamp
`origin + (i + 1) * step`, starting at index zero. The SDK rejects unsafe
timestamps, incompatible model capabilities, mismatched origins, horizons
and strides. It permits up to 512 leads, further bounded by the installed
implementation. The source schema defines the unit and epoch. Combining
forecasts from different origins or units requires explicit alignment.

## Crossed execution

With the default nested plan, the path region / channel yields the region
marginals and the individual joint cells. With `crossed: true`, the scheduler
also emits independent channel marginals. More generally, each eligible
nonempty subset of axes is visited in increasing axis order. Each node has
one canonical parent, the path without its last axis. `axis_index` identifies
the field at that level, including when labels collide. This tree serializes
a lattice without duplicating joint cells. A branch override addresses the
canonical path. Other marginal paths are independent.

Each attempted expansion admits all its nonempty siblings, or keeps the parent
under the resource and support policy. Model `max_nodes` caps the plan budget
even if evaluated siblings are subsequently dropped for transfer size. The
scheduler also bounds cumulative serialized pre-reconciliation estimates at
8 MiB per invocation. Both estimates and cache hits count. The ordinary
output and membership budgets continue to apply.

Crossed groups overlap even for disjoint categories. The model must explicitly
support overlap and may not depend on sequential window context. The default
aggregate uses the unique root sample. A custom aggregator can override
`compose(nodes)` to read all marginals and joints by parent and axis index.
Its default implementation delegates to `aggregate(root, frontier)`. Adding
all marginal counts double-counts observations. Similarly, summing marginal
quantiles requires a joint distribution assumption. No implicit summation
or coherence adjustment is applied.

## Extending an installed model

Declare `Capabilities(forecast=True, max_horizon=..., max_nodes=...)` and
implement the ordinary model lifecycle and `estimate`. A named value can be
a scalar, a vector, a `Structure(fields=...)` containing up to 32 named scalar
or vector fields, or a `Forecast`. A forecast contains a point trajectory
and zero to 19 marginal `Quantile` curves. Each curve has a probability
strictly between zero and one and one value per lead time. Probabilities
must strictly increase, values must not cross at any lead, and all values
must be finite. This representation makes no assumption of independence
between future times.

Capabilities also declare `refinement`, `evaluation`, `composition` and
`uncertainty`, recorded in `Report.methods`. These identifiers describe
installed behavior. They never select executable code from input. Override
`refine(node, policy)` to choose split, keep or merge. Explicit authorized
overrides take precedence. Budget and minimum support checks remain with
the scheduler. `reconcile` adjusts siblings before their descendants are
scheduled. `compose` runs after the final cut for custom aggregation.

For a single forecast, call `model.evaluate(node.estimate, observed)` with
held-out observations ordered at exactly `forecast.ticks`. A model can
override this method for a different metric or multivariate output. The
default returns MAE and, when available, mean pinball loss across quantiles
and leads. With multiple curves it also reports empirical coverage between
the outermost curves and their nominal probability difference. Validate
the observed coordinates before scoring. For rolling evaluation, construct
each origin's admitted input using only history available by that origin.
Fit transforms and select hyperparameters without the held-out periods.
Compare with a forecast that repeats the last observed value and inspect
errors by lead and group. Empirical coverage on a few origins does not
establish calibration.

## Interpreting uncertainty

- `estimate.uncertainty` is a nonnegative **diagnostic** for refinement.
  Examples include dispersion divided by the square root of the sample size
  and average predictive band width. Its scale is model-dependent.
- Forecast quantiles describe a predictive distribution. The outer curves
  describe a predictive band. No finite-sample confidence guarantee follows
  from their nominal probabilities alone.
- `estimate.statistical` is a separate confidence statement for a named
  scalar estimand. It carries a method, level, target, sample size and ordered
  bounds. Only models declaring `confidence_interval` may emit it. The
  `policy.interval_width` threshold requires such a statement. As with all
  diagnostics, the model supplies the scientific justification.

The installed `galadril_inference.models.statistics.MedianInterval` version
`1.0.0` uses the Dvoretzky–Kiefer–Wolfowitz inequality for an IID sample of
size n from a fixed distribution. With epsilon = sqrt(log(40)/(2 n)), the
empirical quantiles at 0.5 ± epsilon bound the lower population median with
at least 95% confidence. Eight samples are required to keep both ranks
interior. The model keeps a zero-width interval by default and otherwise
uses the configured policy. Like the other location estimators, its
`evaluate` method computes MAE on independent held-out values.
This is a fixed-slice guarantee under the sampling assumption.
It does not extend automatically to dependent time series, adaptive selection
of reported slices, simultaneous coverage across cells or future observations.

## Reusing estimates on another worker

After verifying the prior report's signature and reauthorizing the same
principal, deployed revision, sources and projection, the host may pass
`Job(prior=report, ...)` or `execute(..., prior=report)`. The SDK separately
checks model, version, method identifiers, ordered snapshot digest, transfer
budget and replay digest. The replay digest binds all plan fields except
overrides, model metadata and capabilities. A digest is not authorization.

The receiving worker recomputes all grouping and decision logic. It can reuse
an estimate only for a matching path, shape and incoming context. Parent,
shared and previous-window dependencies are reconstructed from the signed
parent-first report. Models that do not opt into reuse always recompute.
Reconciled outputs are never substituted for raw estimates. The local
owner-scoped memo can still reuse pre-reconciliation estimates for unchanged
inputs. Its hit count includes reuse from an authenticated prior. Reports
from before replay support remain readable but cannot serve as replay seeds.

The focused BuildBuddy targets are
`//machine-learning/galadril-inference/tests/core:test_forecast_contract` and
`//machine-learning/galadril-inference/tests/core:test_partition`.
