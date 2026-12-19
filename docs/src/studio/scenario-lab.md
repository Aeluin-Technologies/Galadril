# Scenario Lab

Compare interventions against the same observations, partition tree and
scientific assumptions. Each run produces a signed report. The reference
and earlier results remain available while you retain access to their
inputs. A run never changes real resource assignments or operational state.

## Publish an experiment

1. Publish the input and result types in [GOL Registry](../architecture/gol-registry.md).
   These example entity bodies use the ontology ID `analysis`. Apply your
   tenant's [access policies](../architecture/gol_security.md) to symbols,
   fields, execution, transfer and event publication.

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

2. In Pipeline Builder connect one [text source](../configuration/sources.md)
   to **Partitioned inference**, then directly to one PostgreSQL event sink.
   Choose a dedicated upload pattern that admits both data and replay files.
   For tenant `tenant_a` and group `default`, an example is
   `^tenant_a/raw/default/(?:[a-f0-9]{32}/)?trial-[0-9]+\.txt$`.
   The two steps below show where to bind the symbols. Use the actual source
   ID in place of `observations`.

```yaml
pipeline:
  - step: infer
    type: inference
    input_from: [observations]
    model: galadril_inference.models.statistics.RobustLocation
    ontology_required: true
    params:
      gol_symbol_key: "analysis::Sample"
      gol_transfer_symbol_key: "analysis::Result"
      partition:
        version: "1.0.0"
        features: [reading]
        axes: [{field: region, kind: category}]
        budget: 8
  - step: sink
    type: sink
    input_from: [infer]
    connector: postgres
    ontology_required: true
    params:
      gol_symbol_key: "analysis::Result"
      gol_transfer_symbol_key: "analysis::Result"
      gol_event_symbol_key: "analysis::Result"
```

3. Open **Configure Scenario Lab** on the inference step. Choose **Start
   from the first numeric feature** for a starter, or paste the following
   object into **Scientific plan (JSON)**. Choose **Apply to draft**.
   This sets `params.scenario` alongside `params.partition`.

```json
{
  "version": 1, "seed": 7, "horizon": 4, "replications": 32,
  "workers": 2, "budget": 8192, "levels": [0, 1],
  "variables": [
    {"name":"inflow","field":"reading","mutable":true,"min":0,"max":100},
    {"name":"stock","value":0},
    {"name":"drain","value":2,"mutable":true,"min":0,"max":20}
  ],
  "stages": [{
    "id":"balance","method":"linear","version":"1",
    "inputs":{"stock":"stock","inflow":"inflow","drain":"drain"},
    "outputs":{"result":"stock"},
    "options":{"weights":{"stock":1,"inflow":1,"drain":-1},"noise":0.2}
  }],
  "observe":["stock"],
  "target":{"variable":"stock","op":"le","threshold":10},
  "variants":[{"name":"stress","changes":[
    {"variable":"inflow","value":9,"at":1,"until":4}
  ]}]
}
```

4. Save, review, [publish and deploy](../configuration/pipeline_storage.md)
   the pipeline revision with its ontology and [Vision](../architecture/vision_service.md)
   workers. The deployment must supply the selected model and versioned
   methods. Upload this JSON array as `trial-1.txt` in the matching group.
   Encode GOL `i64` fields as decimal strings.

```json
[
  {"region":"north","tick":"0","reading":1.0},
  {"region":"north","tick":"1","reading":3.0},
  {"region":"south","tick":"2","reading":3.0},
  {"region":"south","tick":"3","reading":5.0}
]
```

## Compare and replay

Open **Explore signed results** or use **Find scenarios** in Analytics
with your pipeline ID and step `infer`. Choose **Open pinned run** to keep
a link to this exact report. Review **Reference, methods and assumptions**.

- In **Partition**, compare the root with each region. The root starts
  with mean inflow 3. Each tick adds inflow minus drain and a Gaussian
  innovation with standard deviation 0.2. The expected final stocks are
  4 for `reference` and 28 for `stress`. Paired draws give a difference
  of 24. The four ticks are simulation steps, independent of input row order.
- In **Edit interventions**, rename `stress` to `alternative`, set inflow
  to 4, enter `trial-2.txt` in **Replay filename** and choose **Run scenarios**.
  The expected final stock is now 8. Open the new pin. Repeat unchanged
  with `trial-3.txt` to reuse both arms. Use **Duplicate scenario** before
  editing to retain two alternatives in the same comparison.
- Use **Add intervention** to combine changes. For example, set drain
  to 3 from tick 2 through 4 when the previous stock was at least 3.
  A window includes both endpoints. A change targets every selected
  partition unless you choose a specific node. Overlapping assignments
  to the same variable in the same partition are rejected.

The first input creates the reference. A replay sends one signed run
coordinate and its data digest, the pipeline revision, step, request ID
and replacement variants. It cannot change the methods, seed, partition
cut, inputs or resource limits. A different scientific plan requires a
new revision. Reuse requires matching reference, method contracts and
plan outside the variants. The report records `base_run`, `parent_run`
and any reused arms in `scenario.reused`.

Studio sends only the bounded control (at most 32 KiB) over its existing
GraphQL connection. `stageScenarioReplay` checks the replay envelope and
ingest authorization, then writes to a new owner-scoped staging key.
`completeUpload` binds the staged revision and group to the signed input
admission. Gateway checks the deployed plan and reauthorizes the evidence
before execution. Browsers do not need direct access to private object
storage for replay. Use a new filename matching the dedicated source.

## Joint interventions and a moving bottleneck

Use a separate deployment with the same wiring and result type. Replace
the input body with `entity Sample { field x: i64; field z: i64; field reading: f64; }`.
Keep `reading` as the feature. Set the partition budget to 32 and use
two category axes, first `x` then `z`. Paste this scientific plan.

```json
{
  "version":1,"seed":7,"horizon":1,"replications":1,"workers":1,"budget":8192,
  "variables":[
    {"name":"x","field":"x","mutable":true,"min":-2,"max":2},
    {"name":"z","field":"z","mutable":true,"min":-2,"max":2},
    {"name":"y","field":"reading"},
    {"name":"jobs","value":20},{"name":"interval","value":1},
    {"name":"first","value":4},{"name":"second","value":2},
    {"name":"serversA","value":1,"mutable":true,"min":1,"max":4},
    {"name":"serversB","value":1},{"name":"waitA","value":0},
    {"name":"waitB","value":0},{"name":"makespan","value":0}
  ],
  "stages":[
    {
      "id":"joint","method":"intervention","version":"1",
      "inputs":{"x":"x","z":"z"},"outputs":{"y":"y"},
      "options":{"edges":[["x","y"],["z","y"]],
        "assumptions":["causal_sufficiency","independent_errors","linear_additive"]}
    },
    {
      "id":"flow","method":"queue","version":"1",
      "inputs":{"jobs":"jobs","interval":"interval","first":"first","second":"second",
        "serversA":"serversA","serversB":"serversB"},
      "outputs":{"waitA":"waitA","waitB":"waitB","makespan":"makespan"},"options":{}
    }
  ],
  "observe":["y","waitA","waitB","makespan"],
  "variants":[{"name":"combined","changes":[
    {"variable":"x","value":1},{"variable":"z","value":1},{"variable":"serversA","value":4}
  ]}]
}
```

Generate the 50 observations below and upload the resulting file to the
second pipeline's dedicated source. The root is the default simulation
scope. Individual cells in this grid lack joint exposure variation.

```sh
uv run --no-project python - <<'PY'
import json
from pathlib import Path

rows = [
    {"x": str(x), "z": str(z), "reading": 2*x + 3*z + error}
    for error in (-0.5, 0.5)
    for x in range(-2, 3)
    for z in range(-2, 3)
]
Path("trial-4.txt").write_text(json.dumps(rows), encoding="utf-8")
PY
```

| Outcome | Reference | Combined | Interpretation |
| --- | ---: | ---: | --- |
| `y` | 0 | 5 | Population response at (0, 0) and (1, 1) under the stated causal graph |
| `waitA` | 28.5 | 0 | Mean wait at station A |
| `waitB` | 0 | 9.5 | Mean wait at station B |
| `makespan` | 82 | 44 | Completion time of the last job |

Adding three servers at A moves the bottleneck to B. The two stages here
are independent. The treatment contrast explains only `y`. The queue
starts empty each tick, serves regular arrivals in order and assumes
constant service times. Check those assumptions against measured
[process evidence](process-intelligence.md) before applying this model.

## Choose what the result means

- **Simulated** values follow the declared assumptions. `spread` is the
  standard deviation of an independent initial Gaussian draw per variable
  and partition. The linear stage's `noise` adds a new innovation per tick.
  Common random draws pair alternatives within a replication.
- **Conditional forecast** uses an existing forecast path covering every
  requested tick. For a partition model returning `forecast`, declare
  `{"name":"path","metric":"forecast"}`, a mutable numeric `offset` and an
  initialized `projection`. Use method `conditional_forecast` version `"1"`,
  inputs `{"curve":"path","shift":"offset"}`, output
  `{"result":"projection"}` and empty options. Only the additive shift is
  editable. This operation keeps the fitted path fixed.
- **Causal intervention** uses Amarth's population response under the
  supplied acyclic graph, causal sufficiency, independent errors and
  linear additive mechanisms. The method checks observed variables,
  rank, at least 16 observations and support for one or two treatments.
  These checks cannot establish the assumptions. Inspect
  [causal evidence](causal-investigations.md) separately. A discovery
  score alone cannot identify an effect.
- **Counterfactual** uses the last factual unit in the admitted sample
  and retains its fitted disturbances. In the joint example, replace
  `intervention` with `counterfactual` in a new revision. Preserve a
  meaningful input order. The reference still applies the reference
  controls, which can differ from that unit's observed treatments.

## Compose stages and partitions

Each variable has one origin, a constant `value`, a numeric `field` in
the admitted projection or a partition `metric`. A field initializes
the scalar from the local mean. Scientific methods can also use its
observations for fitting. Declare bounds for every mutable control.
The deployed method contract can further restrict writable ports.

Stages run in order. Connect a stage's output to a later input by
naming the same variable. Outputs carry forward to the next tick.
Other inputs start each tick from their initial values. For delayed
interaction, each entry in `links` adds the prior `source` node's
`variable` times `weight` to the `target` node's `into` variable from
tick 2. Use exact partition IDs at selected depths. Changes then
override inputs before the stages run. Conditions read the previous
state. Compare like partitions at each resolution. Summing a parent
with its children or summing overlapping windows counts observations
more than once.

### Reuse process measurements and a deployed estimator

A scalar `metric` names a numeric output of the selected node. Use
`summary.processing_ms` to read a single-row process table when the
published model reports durations. A missing measurement, a nonnumeric
field or an ambiguous row fails the run. Detection scores remain scores.
For a process scenario, take the published process plan, disable automatic
investigation, retain only the terminal report sink and add the scientific
program. The process finding stays inside the experiment, outside the
operational incident stream.

For a numerical partition estimator, the following two stages rerun
the published partition plan on each selected population and then
compare the estimate with its original value. In the first example, add
`{"name":"base","metric":"location"}` and
`{"name":"predicted","value":0}` to `variables`. Replace the stages with
this array. For four observations and a partition budget of eight, set
the scenario budget to at least 6,912 work units.

```json
[
  {"id":"evaluate","method":"partition","version":"1",
   "inputs":{"reading":"inflow"},"outputs":{"location":"predicted"}},
  {"id":"compare","method":"linear","version":"1",
   "inputs":{"after":"predicted","before":"base"},
   "outputs":{"result":"stock"},
   "options":{"weights":{"after":1,"before":-1}}}
]
```

The `partition` input keys select feature columns. Each selected column
takes the supplied value for every row in the local copy. The example
therefore compares the median of a constant replacement with the factual
median. Even the reference arm replaces that column with its mean.
Unselected fields and the original observations are unchanged. Output
keys name numeric aggregate fields. This stage reuses the loaded model
and re-evaluates the complete partition plan. Its declared work per
tick is the larger of the observation count and the node budget.
It rejects discovery, forecasting, arbitrary overrides and new artifacts.
Use the dedicated measurement and forecast inputs for those cases.

### Provide a scientific implementation

Only trusted, loaded partition implementations declaring `scenario_safe`
may participate. A deployment can implement
`scenario_methods(self) -> tuple[Simulator, ...]` on its estimator.
Each adapter exposes a versioned `Method` and binds a `Stage` to a
thread-safe `Kernel` in `prepare`. The host provides numerical columns,
initial values and optional forecast curves. A kernel consumes named
ports, previous outputs, a tick and a private seeded generator. Return
exactly the declared output ports and reject unsupported assumptions.
The host refuses ambiguous name/version pairs. Plans supply data only.
Adapters are trusted code and must remain pure. Arbitrary plugin
executables cannot run as simulation steps.

Vision distributes independent commands through its existing worker
pools. Each command keeps its GOL lease, scientific state, fitted kernels
and bounded replication waves inside one worker. Partitions exchanging
state advance together. No trial ships a lease or raw data to another
actor. Cancellation signals the numerical loop, drains active native
calls and discards results. A single long native call is cooperative only
at its boundary.

## Read and reuse signed results

Choose **Outcome** and **Explore scenario** for the trajectory,
distribution and sensitivity of one alternative. Choose **Table to pin**
and **Save as linked dashboard** to retain the selected table across all
partitions. [Linked analytics](linked-analytics.md), pipeline inputs and
authorized plugins can select columns with aliases such as
`amount=@table.scenario_outcomes.mean`. Pin pipeline, step, revision and
run. Use one table per source and keep `scenario`, `node`, `depth` and
`metric` as comparison coordinates.

| Table | What each row adds |
| --- | --- |
| `scenario_outcomes` | Final mean, difference from reference, P05, median, P95, replication count and semantics |
| `scenario_trajectory` | Tick, mean, P05 and P95 |
| `scenario_distribution` | Nonempty final-value bin, lower and upper bounds and count |
| `scenario_risk` | Target comparison, threshold, fraction reached and fraction missed |
| `scenario_sensitivity` | Control variable and final mean minus the mean with all changes to that variable removed |

Quantiles summarize replications. Target frequencies require a target
and varying stochastic **simulated** outcomes. A missing risk table
means no frequency was reported. Neither causal confidence intervals
nor statistical scores give predictive probabilities. Sensitivities
can interact and need not sum to the total change. The Lab compares
user-specified interventions. It does not choose an optimum.

## Isolation and capacity

Registry restricts the whole graph to the source, inference and
event sink above. The only simulation output is a signed
[ESKG](../architecture/eskg.md) report. Keep action graphs, live
investigation triggers, operational writes and external calls outside
the experiment. A method is a trusted deployment dependency. A plan
cannot upload executable code.

The report shares one set of live [GOL obligations](../architecture/gol-runtime-effects.md)
across trials. The receipt interns repeated strings and groups targets
by ontology, instance, revision and operation. Every distinct dependency
remains subject to authorization and revocation when reading or reusing
results. A pin cannot restore revoked access. The existing ceiling of
4,096 dependencies and 128 KiB limit on the encoded partition event
still apply. Reduce the scope or output size if the run exceeds a limit.

The Gateway receipt tests exercise 2,960 distinct field obligations
across 37 instances. Format 4 carries them in 37 groups and round-trips
the entire set. At 1,024 replications the same input would imply
3,031,040 entries if duplicated per trial. Sharing the receipt leaves
2,960 distinct obligations. This is a count of dependencies, independent
of their encoded byte lengths. The boundary test signs and verifies
4,096 and rejects 4,097. New inputs and downstream reads can add
obligations. Grouping by instance alone or retaining just a digest would
lose the field-level information needed for live revocation.

Use up to 8 alternatives, 16 changes each, 12 stages, 8 observed
variables, 96 ticks, 1,024 replications and 8 workers. The scenario
budget allows up to 262,144 work units. Multiply selected nodes, ticks,
replications and total method cost by the number of arms including the
reference. For sensitivity, count an extra arm per distinct changed
variable in each alternative with multiple controls. Each table allows
512 rows. The first example needs 768 work units and 24 trajectory rows.

### Measure performance

Keep the input digest, plan, seed and method versions fixed. Compare
initial execution, one changed alternative and an identical replay.
Record the reused arms, worker count, replications and serialized report
size. Check that identical runs return the same tables before comparing
elapsed times. Separate scientific execution time from upload through
authorized read latency. For deployed coverage use
`//tests/e2e:scenario_lab_test` and `//tests/e2e:scenario_methods_test`
on BuildBuddy.

The [BuildBuddy kernel measurement](https://app.buildbuddy.io/invocation/4d0c5295-4a5c-460b-b7c7-677761521b73)
ran seven timed calls after warm-up with one scope, a four-tick linear
recurrence, two simultaneous controls (one conditional), two workers and
128 paired replications. The two sensitivity paths bring the total to
2,048 stage calls per full run. Each replay returned the same tables.
These times exclude GOL admission, transport, storage and rendering.

| Amarth operation | Median | Maximum | Serialized result |
| --- | ---: | ---: | ---: |
| Full simulation | 21.674 ms | 29.112 ms | 7,080 bytes |
| Both arms reused | 0.067 ms | 0.171 ms | 7,112 bytes |

The [Ray qualification](https://app.buildbuddy.io/invocation/1328e4ed-b1aa-4491-b5b3-2ac416da24b9)
ran two independent resolutions on two actor processes in a single-host
Ray cluster. The results matched local execution before and after the
actors exchanged workloads. This checks reproducibility across processes.
It does not measure multi-host scaling.

The [deployed joint intervention and queue test](https://app.buildbuddy.io/invocation/420aff7c-7694-42ed-83e1-fd0ec287c753)
used 50 input rows and the two methods shown above. The exercise took
61.94 s, including deployment, ingestion and authorized reads. Environment
preparation added 180.37 s to load images, 6.45 s for configuration and
343.05 s for startup. This single run measures integration cost.

The [deployed Studio test](https://app.buildbuddy.io/invocation/725c9233-a016-4cce-be8e-b06fd92e4e7e)
took 124.55 s for the full exercise and 581.22 s including environment
startup, before teardown. Chromium edited one intervention, opened its
pinned result after a reload and submitted an unchanged replay. The test
checked that only the reference was reused after the change, then both
arms on the next run. It also checked the linked analytical snapshot,
a fourth computation over the signed trajectory, denial to an outsider
and loss of access after revoking the original input.
