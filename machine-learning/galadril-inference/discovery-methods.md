# Discovery methods

These installed implementations use the same discovery SDK. Their public class
names have the prefix `galadril_inference.models.discovery.` and version
`1.0.0`. Choose a published algorithm, admitted GOL fields, a stable series
identifier and predeclared candidate axes. The input values are measurements,
never credentials or execution instructions.

```yaml
model: galadril_inference.models.discovery.GroupDisparity
ontology_required: true
params:
  gol_symbol_key: observations::Reading
  gol_transfer_symbol_key: observations::DiscoveryReport
  partition:
    version: "1.0.0"
    features: [reading]
    axes:
      - {kind: category, field: group}
      - {kind: hierarchy, field: region}
    budget: 32
    discovery:
      series: reading_exceedance
      parameters: {threshold: 15}
      alpha: 0.05
      max_axes: 2
      max_depth: 2
```

All models reject unknown parameters, booleans as measurements, and numeric
magnitudes over 10¹⁰⁰. Integer measurements and thresholds must be exactly
representable in binary64. For example, 2⁵³ + 1 fails and 2⁵³ + 2 passes.
Preserve integer types through ingestion because a previously rounded float
cannot recover the original digits. The host further limits the search, which has a model
ceiling of 128 nodes. At least eight observations per analyzed group are
required. Each temporal detector expects two features in the order
`[measurement, tick]`. They sort integer ticks, take the arithmetic mean of
simultaneous observations, and skip groups with fewer than eight distinct
ticks. Choose comparable units and a stable population. Group composition
changes can also move an aggregate.

## Search and interpretation

After the SDK has enumerated the candidate family, each parent ranks
eligible axes by the fraction of variation between their groups. This
fraction is the between-group sum of squares divided by total sum of
squares, evaluated over row memberships. Overlaps count once per group.
The score is multiplied by the fraction of distinct parent rows covered.
Constant inputs and axes with fewer than two eligible groups score zero.

The response representation varies by method. RobustOutlier uses the
stronger contrast in parent median deviations and outlier flags.
SlopeBreak screens on the raw measurement. DistributionShift takes the
maximum across three parent empirical quartile indicators. GroupDisparity
and ThresholdForecast screen on strict per-row event indicators. These
ranks prioritize exploration under resource limits. They carry no p-value.
Equal averages can hide opposite slopes, and quartile screens can miss
tail shifts. Increasing `max_axes` increases recall when support permits.
The controlled tests adjust against the whole predeclared family even
when ranking selects just one axis.

Measured values are observations. Scores summarize evidence. The test
methods bound tail probabilities under a specified null and predictions
describe future events conditional on an explicit model. A proposed
explanation is a hypothesis requiring separate evidence. None of these
outputs identifies a causal effect. Even a strong disparity requires a
separate intervention design, identification assumptions and analysis.

## Exploratory screens

* **RobustOutlier** uses one feature. The score is the largest absolute
  [modified z score](https://www.itl.nist.gov/div898/handbook/eda/section3/eda35h.htm)
  relative to the group median and median absolute deviation (MAD). The
  default `cutoff` is 3.5. Evidence includes the median, MAD, peak reading,
  number above the cutoff and group size. When the MAD vanishes, a nonzero
  deviation saturates the score. This can flag ordinary variation in
  discrete data. Inspect the distribution before escalating.
* **SlopeBreak** fits two unrestricted straight lines for every split with
  at least four distinct ticks per side. The score is the largest absolute
  difference in slopes divided by the root sum of squared slope standard errors.
  Each fit subtracts its first tick and measurement before updating centered
  moments. This reduces cancellation for large offsets. It cannot recover
  changes smaller than the resolution of the original measurements.
  Slopes use original tick units and allow irregular intervals. The first
  tick of the second segment is the reported break. Ties take the earliest
  split. The default `cutoff` is 3.0. A level jump or an extreme value can
  distort the slopes.

Both scores saturate at 10⁶, including positive contrasts with zero noise.
The cutoff must be positive and below that ceiling. Scores are heuristic,
have no guaranteed false-positive rate and carry no p-value. Increasing
the number of candidate splits or groups increases the chance of a flag.

## Distribution and rate comparisons

Both tests use one numeric feature. Each group is compared with all sibling
observations outside the group in its parent, counting each reference row once.
Both sides must contain at least eight rows. For example, an axis encoding a
predeclared historic period and a recent period compares their distributions.
With three or more windows the comparison is against the remainder of the
parent, which can include later observations. Use a cutoff upstream when
conducting historical replay.

* **DistributionShift** accepts no parameters. It computes the maximum
  absolute difference D between empirical CDFs, evaluating each distinct
  observation once and retaining ties. Under the null each sample is IID
  from the same CDF. By the triangle inequality and the
  [DKW–Massart bound](https://doi.org/10.1214/aop/1176990746), splitting
  D proportionally to 1/√n and 1/√m bounds the tail by
  `4 exp(-2 D² / (1/√n + 1/√m)²)`. This is a conservative bound on a
  two-sample statistic. Evidence includes the location and signed CDF gap.
* **GroupDisparity** compares the fractions strictly exceeding `threshold`
  (default 0). For independent binary observations with equal expected rates
  under the null, apply [Hoeffding's inequality](https://doi.org/10.1080/01621459.1963.10500830)
  to the signed difference with weights 1/n and −1/m. The resulting two-sided
  bound at absolute gap D is `2 exp(-2 D² / (1/n + 1/m))`. The unadjusted
  signed difference, rates, threshold and supports are in the evidence.

Both bounds are clipped at one and floored at the smallest positive normal
binary64 number to avoid reporting zero after numerical underflow. The
SDK multiplies the unadjusted bound by the size of the eligible comparison
family and caps it at one (Bonferroni). Both orientations of a binary split
are included. The reported decision threshold inverts the bound using
`alpha / family_size`; it can exceed one when support is inadequate.
A positive finding also requires the corrected bound to be at most `alpha`.

Declare axes and event thresholds independently of the response under
the null. Repeated measures, autocorrelation, post-hoc group definitions,
selection on outcomes or repeated monitoring across snapshots can
invalidate a nominal one-run guarantee. The correction covers this family
only. A small bound does not establish practical importance, unfairness,
an intervention effect or the probability of the null.

## Prospective candidates

**ThresholdForecast** models an event at each regular tick. An event means
the tick mean is strictly `above` or `below` a numeric `threshold`.
Defaults are `direction: above`, `threshold: 0`, `event: risk`,
`horizon: 1`, and `cutoff: 0.8`. Set `event: opportunity` to label
a favorable event. This interpretation belongs to the plan. Choose an
integer horizon from 1 through 128 and a probability cutoff in (0, 1].
Unequally spaced groups are skipped.

Given an unknown constant event rate with a uniform Beta(1,1) prior and
conditionally independent Bernoulli ticks, let a = 1 + observed events
and b = 1 + observed non-events. The posterior predictive probability
of at least one event in the next h ticks is
`1 − ∏(b+i)/(a+b+i)` for i from 0 to h−1. Evidence records the origin,
step, final tick, direction, threshold, counts and posterior mean rate.
The detector forms the predictive fraction with exact integer products
over at most 128 steps and rounds down to the nearest binary64 value at
or below the fraction. This preserves the decision at a binary64 cutoff.
The prior leaves a positive chance of zero events even after all successes,
so a cutoff of 1 is valid and can never trigger an alert.
This model-based probability has no empirical calibration guarantee.
Instability, seasonality or serial dependence require a different model.
Risk and opportunity labels identify candidates for review, without
establishing a cause or triggering an intervention.

## Evaluation on BuildBuddy

Run `//machine-learning/galadril-inference/tests/models:test_discovery_models`
with `--test_output=all` for known alternatives, affine invariance, flat
controls and a deterministic study (seed 34461). Each test method receives
64 independent families of 256 IID standard Gaussian values, each split
into four equally sized groups. Each paired alternative adds six standard
deviations to the first group. Counts refer to families with any signal.
These deliberately strong alternatives are regression checks. They do
not estimate sensitivity to small effects.

For the prospective method, seed 34462 draws 256 independent latent event
rates uniformly, with 32 Bernoulli observations each. The next held-out
event scores the predicted probability against a fixed prior mean of 0.5
(Brier loss 0.25). This controlled check matches the model assumptions.
Production calibration requires separate forward evaluation on real data.

The manual target `//machine-learning/galadril-inference/tests/models:test_discovery_live`
uses a network-enabled executor. It fetches 100 annual observations from
[statsmodels 0.14.4](https://github.com/statsmodels/statsmodels/blob/v0.14.4/statsmodels/datasets/nile/nile.csv)
and checks their SHA-256 digest. The predeclared split follows the
[documented Nile change near 1898](https://github.com/statsmodels/statsmodels/blob/v0.14.4/statsmodels/datasets/nile/data.py).
The test checks the magnitude and both support counts. Dependence over time
and prior knowledge of the changepoint preclude a confirmatory claim.

### Recorded measurements

[BuildBuddy run on 2026-12-16](https://app.buildbuddy.io/invocation/f6237d73-a2b9-4bf7-98ac-87375a7f4a49)
ran all 15 selected targets successfully, including the network data check,
the real temporal router, worker and plugin contracts. At alpha 0.05 the
paired experiments produced the following family-level counts.

| Test | Null families with any alert | Shifted families with any alert |
| --- | ---: | ---: |
| DistributionShift | 0 / 64 | 64 / 64 |
| GroupDisparity | 1 / 64 | 64 / 64 |

For the 256 scans of 256 rows each, time from plan and snapshot construction
through selection of the evaluated findings averaged **1.238 ms**, with
**1.257 ms median** and **1.569 ms p99** (nearest rank). Measurements used a
single Python process on a remote Linux executor. The experiment took 0.326 s
including generation of synthetic inputs. These are sample measurements.
They exclude process startup, storage, transport, authorization, scheduling
and deployment. They do not predict production throughput.

The held-out event Brier loss was **0.154949** over 256 predictions against
0.25 for the prior. The pinned Nile series gave **D = 0.706349** at flow
923, with group sizes 28 and 72. Both orientations of that single change
were reported. They describe the same partition contrast.
