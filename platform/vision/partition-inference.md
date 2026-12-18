# Partitioned inference

[Automatic discovery](automatic-discovery.md) covers detector contracts, authorized evidence, investigation routing and temporal analysis with Amarth.

One published inference step processes a bounded snapshot from an admitted
array or an authorized selection of persistent records. A model evaluates the root, then the scheduler expands selected nodes
into batches and reduces the resulting frontier. The existing worker owns the
model and its native admission slot. Kafka still carries one command and one
result per pipeline step. Separate requests can run on different workers without per-cell broker topics.

## Publish from Studio

1. Publish a GOL ontology with an input type and a report event. The following
   declarations belong inside the ontology. Give each type its own access rules
   under the deployment's SpiceDB and Cedar mappings. The [live lifecycle
   example](../../tests/e2e/partition_scenario.py) includes the complete GOL
   source and uses the normal approval and deployment APIs.
2. Select a text source that admits an uploaded JSON array. In the pipeline
   canvas choose **Add a block → Model → Partitioned inference**. Select the
   incoming source, enter the installed model ID and exact version, and choose
   the admitted row type. Use the ontology field list to select the feature
   names and grouping fields. Order axes from coarse to fine.
3. Set the GOL transfer target to the report type. Add an **Output** block and
   connect it directly to the model. The native ESKG sink uses the same event
   type. Its three GOL targets can all name that type. No entity resolver or
   embeddings are needed.
4. Apply changes and save the main draft. In each block use **Bind GOL
   ontology** against the saved revision. Review and publish the pipeline,
   then deploy the published revision. Provision the usual Vision execution
   profiles for both blocks and the selected tenant and revision. The Local
   and Ray CPU scientific workers include the estimators below.
5. Upload the array through the authorized source. Open the inference block and
   select **Explore signed results**. Choose a snapshot, inspect the aggregate
   and drill into a split. Subdivide, retain or collapse stages an override on
   the node key for a future publication. For a one-off calculation use the
   **replay** input in the run form, select the node and decision, and enter
   a file name and group matching the deployed text source. Studio submits
   a new request and waits for its own signed result. This path requires no
   save, review, publication or deployment. Previously signed results remain
   separate. Changing the axes in a draft clears the old path keys.

```gol
entity Sample {
    field region: String;
    field tick: i64;
    field reading: f64;
}
entity Result {
    field pipeline_id: String;
    field step_id: String;
    field partition_report: String;
}
```

The following pipeline fragment assumes the module is named `analysis` and the
source is named `input`. Bind both blocks before publication. Leave
`capability_id` unset for this native path.

```yaml
pipeline:
  - step: infer
    type: inference
    input_from: [input]
    model: galadril_inference.models.statistics.RobustLocation
    ontology_required: true
    params:
      gol_symbol_key: "analysis::Sample"
      gol_transfer_symbol_key: "analysis::Result"
      partition:
        version: "1.0.0"
        features: [reading]
        axes:
          - {kind: category, field: region}
          - {kind: time, field: tick, width: 10, stride: 5}
        workers: 2
        batch: 4
        budget: 64
        policy: {min_samples: 1}
  - step: store
    type: sink
    connector: postgres
    input_from: [infer]
    ontology_required: true
    params:
      gol_event_symbol_key: "analysis::Result"
      gol_symbol_key: "analysis::Result"
      gol_transfer_symbol_key: "analysis::Result"
```

The worker's GOL schema encodes integer primitives as exact decimal strings.
An i64 field accommodates millisecond timestamps from stored observations.
The following input gives a root median of 3, two regions and five nonempty
windows. A row can occur in two windows. The root counts each row once.

```json
[
  {"region":"north","tick":"0","reading":1.0},
  {"region":"north","tick":"6","reading":3.0},
  {"region":"south","tick":"7","reading":8.0}
]
```

## Select persistent inputs

Use the Studio run form to add sources, or upload a UTF-8 text manifest through
the same authorized Gateway upload as an array. Choose a dedicated source
pattern for the control files. Data objects should not match that trigger.
Use the deployed pipeline and revision IDs, the producing step, a fresh UUID
and keys from the successful upload responses. For example, the following
request concatenates two objects in order. Replace all coordinates with the
actual values.

```json
{
  "galadril_partition": {
    "pipeline": "observations",
    "revision": "published-revision-id",
    "step": "infer",
    "request_id": "4f9a2c01-c30b-4be2-a9ef-89c27eae368c",
    "inputs": [
      {"kind":"raw","key":"tenant/raw/default/nonce1/north.txt"},
      {"kind":"raw","key":"tenant/raw/default/nonce2/south.txt"}
    ],
    "overrides": {}
  }
}
```

All sources must project to complete rows of the receiving GOL input type.
Inputs append observations, preserving multiplicity. There is no implicit
join, resampling, unit conversion or deduplication.

| Kind | Selector and order |
| --- | --- |
| `raw` | Unique Gateway-promoted `key` in the same tenant. One JSON record or an array in stored order. |
| `instances` | `installation` with `capability_id`, `version`, `revision` and `workspace_id`, plus root `ids` in order and `fields` from the approved model projection. The graph context stays on the host. |
| `events` | Signed ESKG event `ids`, `fields`, inclusive `start_ms` and exclusive `end_ms` in UTC epoch milliseconds. Ordered by time and event ID. Use `pipeline` for inference reports. |
| `history` | Same interval and fields, with entity `ids`. The host checks signed tenant, entity, event, state type and time. Ties use event, entity and state type. |
| `pipeline` | Producer `pipeline`, `step`, exact `run` and projected `fields` from the signed aggregate. |
| `replay` | One to four replay inputs without other kinds. Supply each `run_id` and `data_digest`. The new request must have the same principal, deployment, schema generation, model and snapshot. |

For instances, events and history, `fields` can rename a property using
`destination=source`. For example, use
`["region=state_type","tick=@event_ms","reading=x"]` to take the exact
signed RFC 3339 `event_time` in epoch milliseconds and the signed value
of `x` from historical states. Permissions are evaluated on original names.
The host refuses missing inputs and duplicate destinations.

For a scalar report, use e.g. `["region=@step","tick=@observed_ms","reading=location"]`.
For a structured value use `reading=summary.mean`. To produce one row per
future lead, select `["region=@step","tick=@tick","reading=forecast"]`.
Use `reading=forecast.q0.1` for a lower quantile. All trajectories in a row
set must share an origin, step and horizon. Ticks are exact decimal strings.
The `@observed_ms` value is the signed inference command time in UTC.
The [forecast contract](../../machine-learning/galadril-inference/partition-forecasting.md)
explains crossed axes, predictive bands, model-defined composition and
statistical intervals. See the [TimesFM step and measured holdouts](../../machine-learning/galadril-inference/src/galadril_inference/models/temporal/README.md)
for a working forecast implementation.

A nonempty `overrides` map replaces the deployed choices for this calculation
only. Map a returned node key to `split`, `keep` or `merge`. A replay reads
the original admitted sources again and checks the ordered digest. Retained
event and source dependencies remain subject to revocation, including during
repeated refinement. New reports carry a request ID, a run ID and, for
replays, parent and base run IDs. Treat these coordinates as selectors only.

For distributed exploration, submit several independent replay requests
against one base run. Retain unrelated branches in each request to focus
the work on different subtrees. The existing pipeline dispatcher can assign
the commands to separate Local or Ray workers. To join, submit one request
with up to four distinct `replay` inputs naming those branch runs. Gateway
checks every branch and its dependencies and requires the same original run.
The SDK compares shared estimates and their incoming contexts, rejects
conflicts and evaluates any nodes missing from the requested cut. The result
records `parent_run` and the additional `branch_runs`. This is explicit
fan-out and fan-in of pipeline requests. A single worker still schedules the
batches inside one command. Studio submits one replay at a time.


Gateway parses the admitted manifest itself under the live execution lease.
The worker cannot specify SQL, a different principal or a storage endpoint.
The host checks each source, adds its actual flow to the IFC context and pins
the evidence in the write receipt. A missing ID, denied field, changed pin or
exhausted dependency budget aborts the calculation. Limits are 32 KiB per
manifest, 16 inputs, 64 unique IDs and 32 fields per stored selection, 64
observations per event/history selector, 1.5 MiB across serialized groups of
rows and 2 MiB for the host response. Original direct arrays larger than the
replay budget can still be evaluated directly.

## Dimensions and refinement

Each axis reads properties of the released GOL type. The signed binding owns
the available fields. The plan supplies ordering and scale. The worker validates
every complete raw row with the Gateway-exported schema before projecting
only selected columns. The source admission authorizes this raw object.
Grouping by a reference never reads the referenced entity.

| Kind | Fields and semantics |
| --- | --- |
| category | One string or integer key |
| hierarchy | One level per axis, e.g. country then province. Keys are local to the parent. |
| relation | One ID or up to 32 string IDs per row. Repeated links within a row count once. Authorized GOL Ref and List of Ref values contribute their schema-validated IDs. |
| time | Integer ticks in a common epoch, positive width and optional stride. Starts are multiples of stride, including before zero. Windows include the start and exclude the end. Stride defaults to width. Overlap is bounded to 16 windows per tick. |
| grid | The field and longitude give y and x in the same units. Indices use floor division by the positive integer width. |
| h3 | Latitude in field and longitude in longitude, in degrees. Licorne projects both at resolution 0 through 15. Repeated axes project each point again within its parent group. Near boundaries this is a point-based intersection, not H3 index ancestry. |

A possible spatial refinement after region is
`{kind: h3, field: latitude, longitude: longitude, resolution: 7}`, followed by
the same axis at resolution 9. Both properties must exist on the input type.

With no thresholds, all eligible nodes expand. Otherwise at least one of
`heterogeneity`, `uncertainty` and `loss` must meet its threshold. These are
nonnegative, model-defined diagnostics. A missing requested diagnostic fails
the calculation. The supplied estimators use dispersion, dispersion divided
by the square root of support, and mean absolute residual respectively.
These heuristics are neither calibrated intervals nor significance tests.
Calibrate thresholds against held-out data before using them to allocate
production resources.

The scheduler retains a parent with decision `merge` if any sibling fails the
larger of the model minimum and `min_samples`. A `budget` decision preserves the
last complete cut when expanding all siblings would exceed capacity. An explicit
`split` bypasses diagnostic thresholds only. A `keep` or `merge` stops expansion.
Overrides are keyed by 32 hexadecimal characters from a SHA-256 digest of the
parent key, canonical axis and bucket. Unknown or unreachable overrides fail
closed. Siblings have a stable ordering. Earlier parents at the same depth get
first use of the remaining budget.

| Resource | Bound |
| --- | --- |
| Snapshot | 1–16,384 rows, 4 MiB before parsing. The 1 MiB command limit also applies to inline input and transport envelopes. |
| Axes, features, overrides | 12 axes, 32 distinct ordered features, 128 choices |
| Tree | 128 nodes by default, up to 512 including the root, 262,144 additional memberships |
| Parallel work | 1 worker and 1 item by default, up to 8 threads and 64 items per batch, further capped by the model |
| Output | 512 KiB SDK report. Vision reserves 104 KiB for escaped nodes, retaining a parent if a sibling set cannot fit. The full escaped GOL event must fit 128 KiB. |

## Implement an estimator

Import `PartitionModel`, `Capabilities`, `Work`, `Estimate` and `Node` from
`galadril_inference.partition`. Implement the existing model lifecycle
(`meta`, `download`, `load`, `cleanup`) and two methods. A declaration and
estimator for a univariate maximum could look like this inside a model class.

```python
def capabilities(self) -> Capabilities:
    """Declare that independent estimates can run concurrently."""
    return Capabilities(overlap=True, max_batch=8, parallelism=2, reusable=True)

def estimate(self, batch: tuple[Work, ...]) -> tuple[Estimate, ...]:
    """Compute one maximum per work item, in order."""
    output: list[Estimate] = []
    for item in batch:
        (name,) = item.features
        samples: list[float] = []
        for row in item.rows:
            value = row[name]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("Expected numeric input")
            samples.append(float(value))
        output.append(Estimate(values={"maximum": max(samples)}))
    return tuple(output)
```

Package the implementation in the existing model discovery path and include
its Python library in the worker image. Keep executable code out of the
pipeline payload. Pin a new model version whenever code, weights or diagnostic
semantics change. A model with a declared concurrency above one must support
concurrent calls. Batch neighbors must never change an item's result.
Only declare reuse for pure deterministic estimates. Work includes a stable key,
depth, bucket label, axis, immutable feature mappings and the declared context.
Return 1–64 named outputs. Each may be a finite number, a boolean, a label
of up to 256 characters or a vector of up to 1,024 finite numbers. Use
`estimate.number(name)` when a reducer requires a numeric value. An incompatible topology, row count, version
or batch cardinality fails the invocation before any report is published.

The [installed implementations](../../machine-learning/galadril-inference/src/galadril_inference/models/statistics.py)
share the prefix `galadril_inference.models.statistics.` and version `1.0.0`.

| Class | Execution and composition |
| --- | --- |
| RobustLocation | Independent median and MAD. Accepts overlapping memberships. Root aggregation preserves the unique sample. |
| PooledMean | Disjoint children, one parent pseudo-observation. Reconciles sibling means to the parent's weighted mean before the next level. Loss describes the fit before reconciliation. Aggregation weights the final cut by support. |
| WindowSmoother | Requires a single final disjoint time axis. Each nonempty window averages its sample mean and the previous level equally. Series reset per parent and independent series can share batches. The root summarizes the input. Each estimate reports a level and a categorical direction. |

A fourth context mode, `shared`, passes the root estimate to every descendant.
Use `reconcile=True` to implement a sibling adjustment and `aggregation="custom"`
to implement a frontier reduction. The implementation owns the algebra and
must account for overlaps. Sequential context forbids post-hoc reconciliation.

## Replay, authorization and operations

The report records the node byte budget separately from the plan.
The input digest covers the ordered projected observations and the plan digest
includes defaults and overrides. The report carries the installed model and
version, pipeline and runtime revision, block, ontology, generation, schema
source revision and input symbol. Preserve source order and immutable artifacts
for replay. Replaying a report with the same command time, source and record identity gives
the same scoped event ID. A changed report produces a distinct event.

Vision reuses a loaded engine per artifact origin. A worker retains only its last
successful estimate map in memory. An entry binds the model, version,
capabilities, work key, feature content and context. Gateway partitions reuse
by verified source origin, principal, flow and deployment. The worker also
binds the admitted projection. Older hosts fall back to the exact admission.
Each invocation still needs a fresh live authorization. A different worker
starts with an empty local memo. A signed replay can seed it with matching
unreconciled estimates after reauthorization. The scheduler rebuilds grouping,
context and decisions. A changed generation or projection prevents reuse. No cache entry grants a
read, transfer or write. The SDK also accepts an explicit owner-scoped
`Memo` for repeated calculations over changing snapshots.

The sink checks the direct producer and event target, obtains the protected
write receipt and commits the event and authorization outbox under the usual
fence. The Gateway query returns at most eight candidate reports after checking
pipeline and event access, signed producer, current deployment, field grants,
source dependencies and IFC. Retiring a deployment or revoking a dependency
can remove a previously visible result. No receipt or raw storage path is
returned by this query.

```graphql
query Results($pipeline: String!, $step: String!, $run: String) {
  partitionReports(pipelineId: $pipeline, stepId: $step, runId: $run)
}
```

Omit the run to list recent results, or supply an exact run ID to look beyond
the recent window. The returned strings contain JSON reports. The Vision
database provisioner creates partial indexes for recent reports and exact
run IDs in migration `009_partition_reports.sql`. Apply it before enabling
high-volume reads. The sink mirrors the run ID into the record ID. This is
only an index key. Gateway checks the signed inner ID and rejects ambiguous
matches. Existing reports without run IDs remain available in the recent list.

Add the partition widget in Dashboard Builder to load the latest available result
or pin an optional run ID. The exported layout contains only selectors. For
automatic consumers, bind the coordinates in the deployed step instead of
copying predictions into another data store. The [Amarth guide](../amarth/README.md)
documents the signed observation and forecast input and time semantics.

The Vision span
`vision.inference.partition` records node and reuse counts without bucket
labels, features, user IDs or opaque handles. A failed batch aborts publication,
drains current native work and leaves the previous SDK estimate map intact.

## From a measured gap to an intervention search

[Scenario Lab](../../docs/src/studio/scenario-lab.md) can return a draft
problem alongside a signed ESKG partition report. Declare a target and
bounded mutable controls. Vision looks for a missed terminal target on
the reference arm or a nonzero estimated risk of missing it. It follows
stage inputs and cross-partition links upstream from the target. It
prefers controls with measured effects in the affected partition and
retains up to eight, using their declared endpoints and any constant
starting value. Review the domains and scientific assumptions before
publication, especially for discrete simulators with narrower requirements.

The proposed objective maximizes the fraction of replications satisfying
the target across **all** selected nodes simultaneously. A ceiling uses
the maximum across nodes, a floor the minimum. The draft requests up to
16 evaluations per pass and at least 16 independent validation draws.
Check the deployed work budget before accepting it. Publication of a
new pipeline revision is required to run the proposal. Replaying a signed
result can continue a published search but cannot replace its objectives,
constraints, methods or limits.

The report retains up to 32 ordered signals. Target gaps and risks come
first. Discovery signals refer to active findings on the same node.
Look up their kind and uncertainty in the original discovery evidence.
Diagnostic values come from the upstream variables bound to the
estimator's metrics or singleton result tables. Sensitivity is measured
by omitting a control in an existing variant. Only an outcome produced
by a declared causal intervention stage receives the mechanism label.
Priorities order review and have no probability interpretation.

A trusted estimator can implement
`optimization_solvers() -> tuple[Solver, ...]` with the
[Amarth candidate generator protocol](../amarth/src/amarth/optimization_contract.py).
The deployment supplies the implementation. A manifest can only select a
name and version. The worker keeps model state and credentials out of
candidate proposals. Each job runs under the existing admission lease.
Independent jobs can occupy distinct [Ray actors](execution_adapter/README.md).
Replicas within a job share its bounded local worker pool. The signed
report, including search evidence, remains subject to the 128 KiB event
limit. Reduce the number of retained alternatives, variables or scopes if
the projection would exceed it.

## Append a decision to an optimization run

[Decision Learning](../../docs/src/studio/decision-learning.md) reuses the
isolated pipeline, authenticated replay scope, GOL flow and ESKG event.
Each command creates a new run with the previous run as parent. The worker
checks the admitted data digest and original partition coordinates,
preserves the simulation and its optimization proof, and evaluates only
the observation cohort. Replaying a decision as a fresh simulation or
replacing the plan in a decision command is forbidden.

Use `stageScenarioReplay` followed by `completeUpload` as in Scenario Lab.
Keep the exact pipeline, revision, step and one pinned replay input in
`galadril_partition`. Supply a new UUID for each request. Set
`galadril_partition.decision` to an object like the one below and omit
`scenario` and partition overrides. Replace the sample node with the
original terminal outcome's key.

```json
{
  "version":1,"kind":"register",
  "protocol":{
    "indicator":"stock","population":"pilot",
    "nodes":["0123456789abcdef0123456789abcdef"],
    "objective":"min","threshold":2,"horizon_ms":86400000,"grace_ms":3600000,
    "design":"randomized","cost_weight":0,
    "assumptions":["random_assignment","no_interference","consistency","positive_support"],
    "method":"paired_policy","method_version":"1"
  }
}
```

Registration optionally accepts a sibling `study` with `entity`, `run` and
`graph`. Gateway pins the exact signed investigation receipt. Only leaf
studies are eligible. Release requires live entity, field, dependency and
receipt checks. A digest supplied by the caller is rejected.

For each next request, set `inputs` to one `kind: "replay"` record with
the parent `run_id` and `data_digest`. Retain `version: 1` on each command.

| Kind | Additional fields | Result |
|---|---|---|
| `approve` | `candidate`, `reason` | Attested feasible choice |
| `execute` | `receipt`, `fraction` | Attested implementation and start time |
| `observe` | `rows` or `key` and `sha256` | Cumulative learning or the one independent forward evaluation |
| `freeze` | None | Fixed revision, new time boundary and empty evaluation cohort |

The raw object contains a JSON array, up to 32 KiB. Gateway resolves it
under the admitted subject, checks the digest and retains the object
revision as a dependency. Only observations and their digest enter the
report. Limits are 32 events, 128 distinct units per branch, 64 rows per
batch and 32 estimable node-context cells. Reserve space for the holdout
and stay within the existing 128 KiB signed event and dependency limits.
No historical event is modified. Input revocation also applies to dashboards
and subsequent signed projections.

Trusted models may expose `decision_methods() -> tuple[DecisionMethod, ...]`
using the [Amarth port](../amarth/src/amarth/decision_contract.py).
Name and version select a unique installed implementation. Its contract
declares capabilities, requirements, assumptions, evaluation, learning
and revision methods. The worker checks that the contract remains unchanged.
A method receives the protocol, reference and approved forecasts, executed
share, designated cohort and optional frozen revision. It cannot replace
the original search or return another proposal during validation.
The built-in method accepts binary assignments and scalar outcomes.
A deployment is responsible for validating the science of extensions.
Plugins may read authorized analytical projections without installing
scientific code or obtaining operational authority.

## Verification and cost

Run the following targets on BuildBuddy with the repository's CI credentials.
The network-enabled execution platforms allow the native Licorne wheel to
resolve its Cargo dependencies. These commands do not publish images.

```sh
bazel test --config=ci --config=ci-push --nostamp \
  //machine-learning/galadril-inference/tests/core:test_partition \
  //platform/vision/scientific_worker:test_scientific_worker \
  //platform/vision/tests/compute:test_tasks //platform/ontology/tests:test_gol_runtime \
  //platform/registry:semantics_test //services/gateway:gateway_test \
  //front/dashboard:pipeline_test //tests/e2e:partition_inference_test
bazel test --config=ci --config=ci-push --config=release --nostamp \
  //tests/e2e:partition_forecast_test
bazel test --config=ci --config=ci-push --nostamp --nocache_test_results \
  --test_output=all //machine-learning/galadril-inference/benchmarks:partition_runtime
```

The [interservice validation](https://app.buildbuddy.io/invocation/94c52eb3-23bd-4270-ae1c-416607076487)
published one pipeline, uploaded seven files and read five signed reports.
The [scenario](../../tests/e2e/test_partition_inference.py) compares a direct
array with two separately admitted objects, changes the cut by replay,
projects an earlier result and joins two branches. Revoking the SpiceDB
parent edge of one source hides all four dependent runs, including the
exact lookup of the join. The independent array remains visible. This took
497 s including service startup and teardown. A separate cold worker with
TimesFM reproduced an MAE of 11.89 for the eight held-out years in 558 s
including provisioning. These scenarios use the native Local worker.
They do not measure scaling across a Ray cluster.

The microbenchmark checks each output against full recomputation, discards a
warm-up and times 30 alternating snapshots of 8,192 rows, 64 groups and one
changed row. It includes grouping, hashing, validation, inference and reduction.
It excludes model bootstrap, JSON decoding, GOL, Kafka and persistence.
An illustrative [Linux x86-64 BuildBuddy run](https://app.buildbuddy.io/invocation/5c3d6a48-7b08-457f-89b8-19e6a4bd80ae) measured the following.

| Workers | Reused nodes / 65 | Median ms | p95 ms | Rows/s at median |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 0 | 12.01 | 16.51 | 682,092 |
| 4 | 0 | 18.28 | 28.79 | 448,210 |
| 4 | 63 | 17.26 | 24.52 | 474,566 |

With this inexpensive median the sequential computation was fastest.
The incremental run saved 1.02 ms at the median relative to four threads
without reuse.

A second case on the same executor compared a full crossed calculation
(two axes of eight levels, 81 nodes) with joining two serialized worker cuts
on a fresh model. Over 30 iterations, full recomputation took 38.13 ms
at the median and 65.58 ms at p95. The join reused 81 estimates and took
20.08 ms at the median and 31.56 ms at p95. Timings include deserializing
the cuts and checking compatibility. They exclude producing the initial
cuts, fetching records and rechecking grants.
Measure representative workloads before raising concurrency. These observations
describe a single executor run and do not establish an end-to-end service SLO.
