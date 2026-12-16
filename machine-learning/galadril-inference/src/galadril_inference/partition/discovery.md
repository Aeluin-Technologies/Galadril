# Discovery on authorized partition work

Use a normal installed model, its version and an admitted GOL projection.
The pipeline controls the candidate axes, response features and search budget.
For example, the following `params.partition` value compares distributions with
`galadril_inference.models.discovery.DistributionShift` on a numeric feature.
Each row must be an authorized observation for the selected symbol.

```yaml
version: "1.0.0"
features: [reading]
axes:
  - {kind: category, field: group}
  - {kind: hierarchy, field: region}
budget: 48
policy: {min_samples: 12}
discovery:
  series: reading_shift
  alpha: 0.05
  max_axes: 2
  max_depth: 2
  parameters: {}
```

The scheduler only considers axes supplied in the plan. It does not infer a
license to read other fields. Candidate axes must be distinct. Discovery
requires independent comparisons. It excludes custom aggregation, sibling
reconciliation, sequential context, crossed mode and the separate forecast
request. The detector owns its thresholds. The only supported policy for this
mode is minimum sample size. A predictive detector can declare its own
forecast horizon in the validated parameters.

## Implement a detector

Subclass `DiscoveryModel` and implement the existing model lifecycle and
`capabilities()`. The normal `execute` and `Job` paths run the scan. Use
`overlap=True` in capabilities only when overlapping relation memberships
or windows are scientifically appropriate. Each child is compared to the
parent minus that child's row indices. This excludes every child observation
from its own reference even if siblings overlap.

- `detector(parameters)` must reject unknown keys and unsupported values.
  Return a `Detector` with method and evaluation identifiers, assumptions,
  phenomenon, kind, minimum sample size and minimum reference size. At most
  16 parameters may be supplied. They are public scientific settings included
  in signed reports. Do not put credentials or sensitive row data in them.
  A zero reference minimum also evaluates the root without peers. Child
  groups equal to their whole parent are skipped.
- `rank_axis(axis, work, groups, parameters)` returns a finite score.
  The tuples in groups contain local indices into the parent work rows.
  The default prefers broad support and balanced group sizes. Larger scores
  rank first. A canonical digest breaks ties.
- `compare(comparison)` returns a `Signal` or `None` if evaluation is
  impossible. Both the sample and disjoint reference expose only ordered
  feature projections. The detector supplies a signed or unsigned value,
  threshold, decision, nonnegative search priority and one to sixteen
  finite, named numerical evidence fields. Keep these fields suitable for
  release under the output symbol. Use an explicit inactive signal for
  negative evidence. Skipped and unevaluable groups do not resolve alerts.

The host binds a finding's identity to the model, version, metadata, detector
declaration, parameters, alpha, features, series and ordered axis/bucket path.
The key is stable across input changes and changes of ranking. Distinct orders
of a joint cell have different peer populations and therefore different
identities. The key is meaningful only within the independently authorized
deployment and producer lineage. It is not a read capability.

## Interpreting evidence

An observation describes measured data. A score summarizes an anomaly using
a detector-specific scale. A hypothesis is a candidate explanation. None of
these kinds accepts probability or test fields. A prediction must supply a
probability in [0,1] and explicitly state the event model and assumptions.
Calibration needs separate validation on held-out outcomes. A test must
supply a valid raw p-value under its null hypothesis. Only tests receive
an adjusted p-value. These operations cannot establish a causal effect.
Downstream causal analysis requires a separate identification strategy.

Each node reports its support and, when compared, the reference size.
The estimate mirrors numerical finding fields, including `active` as 0 or 1,
for consumers of ordinary partition values. Report aggregates count evaluated
findings, active findings and the full comparison family. Read
`discovery.findings` for the semantic type and method-specific evidence.
A node's `axis_index` addresses `discovery.axes`. Follow the parent links
to recover the full path.

## Selection, error control and resource limits

The planner enumerates all eligible ordered paths without repeating an axis,
breadth first in a deterministic axis order. It reads only memberships and
sample counts during enumeration. A test cannot use an outcome feature as
an axis. Candidate definitions and group membership must be fixed in advance
or independent of outcomes under the null. The host cannot detect proxies
for the outcome or post-hoc choices of features.

The family includes the root when eligible, both directions of binary
comparisons, deeper paths and axes that ranking or the execution budget
later omits. It is bounded before scoring at 4,095 nonroot candidates and
262,144 enumerated memberships. Oversized dimensions can be skipped. A skipped
dimension cannot later contribute findings. The detector must account for
any additional search internal to a single comparison. For each of the M
eligible tests, the SDK reports min(1, M × p). A positive test also requires
that this value be at most alpha. The union bound controls the probability
of one or more false positives across this family under valid marginal
p-values, even for dependent comparisons. There is no automatic control
across successive runs, separate detector models or redefined candidate
sets. Preallocate alpha across those analyses where needed.

The search attempts up to `max_axes` complete eligible sibling sets per
parent. It considers lower-ranked dimensions when a larger split cannot fit.
Active groups are explored in descending detector priority subject to
`max_depth`, the smaller of the plan and model node limits, the byte envelope
and 262,144 sample-plus-reference row visits. The `truncated` flag records
resource cuts. Deliberate ranking and threshold selection can still leave
unevaluated candidates when this flag is false. Comparisons are serial within
one job and consume the existing worker admission. Split, keep and merge
overrides operate within the same predeclared family. Replay requires the
usual authorized data and plan pins. Comparisons are recomputed because
their peer populations contribute to the evidence.

Use `//machine-learning/galadril-inference/tests/core:test_discovery_contract`
to verify the family bound, rank changes, peer disjointness, signed replay,
explicit negatives, transfer budgets and rejection of inconsistent metrics.

## Evaluation

Declare ordered feature roles and the public defaults applied by the method.
The signed report contains the resulting role-to-field mapping and effective
options. Compare only observations from the same population and horizon.
Pass an independent set of labels to
`model.evaluate_findings(report, {finding.key: observed_event})`. Keys must
belong to this report. Omit unreviewed comparisons. The default computes
confusion counts, precision and recall where defined, plus Brier loss for
predictive probabilities only. An implementation can override the method
to match its declared evaluation design. Using only alerted cases biases
false-negative and calibration estimates. The
[method study](../../../discovery-methods.md) includes a forward holdout.
