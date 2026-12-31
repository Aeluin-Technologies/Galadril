# Amarth

The [paired field study](PAIRED_RESULT.md) gives one offline example with a
frozen contrast, an explicit rival, a replayable result and scope limits.

Use [Causal investigations](../../docs/src/studio/causal-investigations.md)
to test explicit DAGs, investigate time series, run interventions and inspect
signed evidence. The opt-in study API separates identified contrasts from
candidate links produced by the legacy router.

The [offline temporal profiles](TEMPORAL.md) retain full PCMCI+ and
experimental LPCMCI frames. Only PCMCI runs in the online discovery router.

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

An immutable `ObservationWindow` can carry scalar states, dense vectors and
ESKG relationships. The temporal router excludes packed vectors by default.
Callers of `analyze` may explicitly supply up to 16 fixed coordinates per
vector. Fitting PCA across the timeline would leak future observations.
A supplied coordinate needs its own causal justification for adjustment.

The grid is anchored at the window start and includes observations at both
endpoints. For an offset-aware instant, the tick is the exact elapsed UTC
duration divided by the positive bucket duration, rounded down. With 100 ms
buckets, 299,999 µs falls in tick 2 and 300,000 µs starts tick 3. Dense
features, relationship counts and sparse time studies use this same rule,
including across repeated local hours. Independent-unit studies retain
their record positions. Size dense requests for the elapsed span and
feature width, even when observations are sparse.

Vision floors the admitted occurrence against the UTC epoch. Its duration
parser still accepts whole seconds or coarser units. Source commitments
retain the original offsets. Selection replay compares bounds by instant
and rechecks the cohort. Preserve any historical report whose selection
fails replay and request a new authorized investigation before reuse.

Empty buckets preserve elapsed time. The router never interpolates, fills
from either direction, or pools short windows. It trims incomplete margins
and requires a contiguous run of complete rows at the original cadence.
An internal hole disqualifies the window. The minimum is the larger of 30
and `3 * tau_max + 1`. Only the selected numeric features determine the
complete sample count and lag budget. `samples_processed` counts complete
rows before window admission. `windows_analyzed` counts windows actually
submitted to Tigramite after budgeting. Zero means abstention, even if the
report contains measured rows. Static reports use null for this count.

In the deterministic [fixture](../../tests/e2e/test_causal_fixture.py), 30
measurements on a 1,801-bucket grid give a maximum lag of one. The three
regular cases retain the injected delay. All twelve irregular cases abstain.
The former filled grid yielded both directions in all fifteen cases. Filling
and lag selection changed together. These fixtures measure a change in
coverage and do not estimate retrieval quality or error rates in the field.

### Interpreting PCMCI results

The [PCMCI adapter](src/amarth/discovery/pcmci.py) runs Tigramite 5.2.10.1
once per window with analytic partial correlation (ParCorr). Interpret the
tests only with regular sampling, stationarity, adequate history and
conditioning rank, and a plausible linear model with Gaussian innovations.
Causal interpretation additionally requires defensible lag bounds, causal
sufficiency, the causal Markov and faithfulness assumptions, and absence of
selection bias. A selected link alone cannot establish these conditions or
identify an intervention effect.

For each window, `p_value` is the raw momentary conditional independence
(MCI) p-value. Tigramite's `get_corrected_pvalues` computes `q_value` as its
Benjamini-Hochberg adjustment across all ordered pairs at lags 1 through
`tau_max`, including self-history. Lag zero is excluded. FDR control depends
on valid tests and appropriate dependence assumptions. A missing or malformed
probability tensor, invalid positive-lag probability or adjustment below the
raw value raises `ValueError` before edge selection. Positive-lag ParCorr
statistics must also be finite and in `[-1, 1]`. The pinned SciPy
`pearsonr` already clips rounding errors at these bounds.

For each distinct source and target, Amarth retains candidates with
`q_value <= mci_alpha` and absolute partial correlation at least
`min_effect_size`. The smallest adjusted value wins, then the largest
absolute correlation, then the earliest lag. The raw and adjusted values and
signed statistic all refer to that lag. The legacy `confidence_score` of
`1 - q_value` is a ranking heuristic without posterior calibration.

The [router](src/amarth/router.py) retains an ordered list of typed
[`WindowEvidence`](src/amarth/observations.py) records on each consensus
edge and its `CausalLink`. Each record identifies the first and last sampled
timestamps, row count, edge support, lag, signed partial correlation and
local MCI and BH values. Legacy reports without a recorded statistic leave
it absent. Never reconstruct it from the median across windows. A
non-supporting window records no edge statistics. Its omission of the edge
does not establish independence. Only analyzed windows enter the denominator,
after cadence checks, minimum-sample filtering and any window budget.

The router chooses the lower median of the observed supporting lags and
the signed statistic from the earliest supporting window at that lag.
For example, lags 1 and 5 give lag 1 even when their signs differ. A
historical summary with an unsupported lag or a conflicting statistic
fails validation. Preserve the archive and recompute from authorized
source windows. Vision uses separate cache generations 17 (discovery)
and 16 (explicit study) to avoid reusing pre-change conclusions.
Discovery collects the admitted window before lookup. Its key covers
ordered observations and vectors, scope sizes and the multiset of
relationships. A change to a retained relationship receipt can invalidate
reuse even if its numerical features remain unchanged. The key cannot
authenticate an observation or serialize revocation with publication.

The private `AmarthRouter.discover_pcmci_windows` profile retains every
positive-lag MCI test, including self-history and nonsignificant cells.
For each regular window of width d and lag limit L, SciPy checks the
Tigramite BH adjustment across all d²L tests in canonical order. This
check covers the adjustment only. Raw statistics still require a replay
against the same authorized observations. Admission requires a full-rank
centered design after the 2L cutoff and may exclude short panels.

Link-level p and q are available only for one
analyzed window. Even one supporting window among several leaves both fields
absent. For temporal links `score_kind=window_support_fraction` means the
legacy `confidence_score` equals `stability`, the fraction of analyzed windows
supporting the edge. This frequency provides neither a pooled significance
test nor a calibrated probability of causation. Static prior scores retain
their supplied meaning.

[Vision](../vision/src/galadril_vision/causal/runner.py) projects this summary
to the existing GOL contracts. The observation path publishes only the
authorized run summary and cannot emit CAUSES edges. The closed CausalLink and
CausalRun schemas do not carry individual window records. Root estimate
columns carry equal temporal scores and stabilities, without a score-kind
field. [Gateway](../../services/gateway/src/application/usecases/causal.rs)
checks column alignment and exposes nullable p and q separately for
[GOL analytics](../../services/gateway/src/application/usecases/gol/host/sources/analytics.rs).
Keep the authorized Amarth report for window-level audit. Do not reuse
historical Vision summaries with pooled statistics or imputed values.
The current Vision router still uses the consensus projection. It does
not invoke the private full-family replay for each published summary.
The independent [window qualification](../vision/execution_adapter/qualification/pcmci_windows.py)
uses only the adjusted value.

Earlier adapter revisions copied the adjusted value into both fields.
Existing records remain unchanged. Equality can also occur legitimately,
so use producer provenance to identify affected records. Recovering a raw
value requires rerunning the authorized source window with its original
settings and the corrected adapter.

### Structural eligibility

The router emits `counterfactual_ready = false` and
`supports_counterfactual = false` even for acyclic priors, stable temporal
links and effects that passed refutation. It has no evidence of fitted,
validated structural mechanisms or recovery of an individual's noise.
A missing link flag defaults to false. The static graph projection strips
prior eligibility flags and model names from copied edges. It leaves the
caller's graph and existing stored flags unchanged.

Strict mode rejects a cycle in the selected prior or temporal consensus.
The router cannot record a revision with removed edges and a new validation
decision. With `strict_dag=False` it accepts a cyclic consensus only for
temporal observations and requires integer lags in `1..tau_max` on every
retained edge in every supporting window. Static cycles remain invalid.
The router keeps both directions. All temporal discoveries, including
acyclic ones, remain descriptive. Collapsing time cannot supply a valid
adjustment set. A separate investigation must specify the intervention,
estimand, covariate timing and identification assumptions.

Direct [DoWhy estimator](src/amarth/estimation/dowhy.py) calls require an
acyclic graph in both modes. A cycle raises `ValueError` before path
selection or identification. By default an edge marked `conflict_dir`
also prevents estimation. With `strict_dag=False` an acyclic input keeps
all supplied orientations, including disputed ones. The estimator never
chooses or removes an edge to resolve a conflict.

Version 2 of `amarth.additive` records the [DoWhy backdoor
adjustment](https://www.pywhy.org/dowhy/v0.14/_modules/dowhy/graph.html)
in sorted order. The identification detail `dowhy_backdoor:[]` means the
provider selected no covariates. Version 1 reported treatment parents,
which can differ from the selected adjustment. Keep that distinction when
reading historical reports. Missing or repeated names, unobserved variables,
the treatment, the outcome or any treatment descendant invalidate the
receipt. [NetworkX](https://networkx.org/documentation/stable/reference/algorithms/generated/networkx.algorithms.d_separation.is_d_separator.html)
checks d-separation after outgoing treatment edges are removed from a copy.
Failure yields `unverified_backdoor_adjustment` and withholds downstream
results for this method, graph and scale. The check concerns the total
effect under the assumed graph. It cannot verify the graph, overlap,
structural equations or individual counterfactuals.

For forward interventions and factual counterfactuals, `WhatIfSimulator`
fits a continuous, invertible additive-noise model to a caller-supplied DAG
and numerical observations. Each graph label must identify a column. Labels
of parents of the same node must be mutually orderable so DoWhy can use a
stable feature order. Fitting leaves the supplied graph untouched.
Counterfactuals recover observation-specific noise before applying the
intervention. Their interpretation depends on the supplied causal model and
its assumptions.

The online router uses PCMCI for temporal discovery. Static input to the
router still requires an existing ontology or analytical `prior_graph`.
The separate [offline static provider](STATIC.md) preserves candidate
equivalence classes without publishing edges or changing the router.

Heterogeneous estimation uses EconML `LinearDML` with analytic inference,
bounded cross-fitting and single-threaded LightGBM learners. Declare one
scalar `pre_treatment_modifier` and supply the full observed DAG with one
finite scalar column per node. The modifier must be a parent of the outcome
and cannot descend from treatment. The caller must establish measurement
timing and causal sufficiency. DoWhy selects adjustment variables separately.
Amarth checks that adding the modifier keeps backdoor paths blocked.
Conditional study method version 4 requires each candidate graph to declare
`independent_sampling_units`, `pre_treatment_modifier`, `overlap` and
`linear_effect_modification` alongside `causal_sufficiency` and
`independent_errors`. Absence triggers abstention. A declaration records
an assumption and still needs support from the design. Block size one
cannot justify independent folds for repeated measurements of one unit.
Admitted sampling records require nonempty, unique observation identifiers.
One signed observation can contain multiple distinct declared unit slots.
Distinct records can still concern the same individual. The design owner
must establish independence across records and slots before using this profile.
If any modifier value repeats, require the contrast to lie inside every
level's empirical treatment range. A singleton then forces abstention.
Fully distinct continuous values still require external overlap evidence.
Neither marginal support nor this screen certifies conditional overlap
across all adjustment covariates. The adapter
requires exactly one finite effect per observed row before aggregation.
`prepare_embeddings` is descriptive only. The estimator rejects
`embedding_col` because projecting a vector does not justify adjustment.

DoWhy subset refutation is limited to five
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
