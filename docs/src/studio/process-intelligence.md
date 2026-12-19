# Process intelligence

Start from an authorized population of occurrences. An occurrence has one
identity even when it touches several objects. A trace is the view from one
object. A resource allocation, a trace and a completion have different
denominators.

## Build a pipeline

1. Publish GOL types for the occurrences and result. Use the existing symbol,
   field, transfer and event policies for the tenant. A minimal projection
   for the example below uses these entity bodies.

```gol
entity Operation {
    field operation_id: String;
    field verb: String;
    field participants: List<String>;
    field finished: i64;
    field started: i64;
    field service: String;
    field cohort: String;
}
entity Result {
    field pipeline_id: String;
    field step_id: String;
    field partition_report: String;
}
```

2. In Studio add **Partitioned inference**, select the admitted input and
   transfer symbols, enable discovery and configure the method. An approved
   plugin may propose the ordered roles, implementation, parameters, permitted
   transitions and dashboard. Review the proposal before applying it.
   The plugin has no choice of tenant, source grants, revision or run.
   The following block uses the ontology identifier `analysis`.

```yaml
model: galadril_inference.models.process.ObjectCentricProcess
ontology_required: true
params:
  gol_symbol_key: "analysis::Operation"
  gol_transfer_symbol_key: "analysis::Result"
  partition:
    version: "1.0.0"
    features: [operation_id, verb, participants, finished, started, service]
    axes:
      - {kind: category, field: cohort}
    budget: 8
    discovery:
      series: access_cycles
      max_axes: 1
      max_depth: 1
      parameters:
        optional: "start_ms,resource"
        no_rework: true
        detail_depth: 1
```

3. Connect the native ESKG output directly. Set its GOL symbol, transfer
   and event selectors to `analysis::Result`. Bind the saved blocks to the
   revision, review, publish and deploy the Vision profiles. Submit a complete
   JSON array to the admitted text source or pin a historical input manifest.
   Serialize GOL i64 values as decimal strings. The source must retain stable
   occurrence IDs, consistent time units and globally distinct object keys.
   Qualify local identifiers with their object type when needed.
4. Open **Explore signed results**. Inspect the root graph, select a link
   for its witnesses, search the full paginated tables, and compare with
   another admitted run of the same revision, generation and method.
   Set `detail_depth` from 1 to 12 to include local graphs and tables down
   to that depth. The default retains only numeric findings in children.
   Use **Process scope** to switch between the full population and an
   evaluated partition. The dashboard pins the current selection.
   Replay a split, keep or merge to explore another cut. A replay has its
   own lineage and leaves live monitoring and investigations unchanged.

## Measurements and their limits

The method reads event ID, activity, object ID or list and completion in
milliseconds, then the fields named by `optional` in order. Only declare
roles the population supplies. A scalar state requires one object.
`object_types`, `qualifiers`, joint `state` and `object_ready_ms` are ordered
string lists aligned with the participants. Each readiness value is a
canonical decimal tick. A single object must retain its type across the run.

| Evidence | Interpretation |
| --- | --- |
| Completions only | Activity counts and the order of reported completion times. Equal points remain ambiguous. |
| `start_ms` | Processing spans, object elapsed spans, gaps and positive overlaps. A gap alone does not establish waiting. |
| `ready_ms` and start | Wait from readiness to start. With `resource`, peak queue counts simultaneous admitted waits assigned to that resource. |
| `object_ready_ms` and start | Synchronization spread from first to last participant ready. A shared event alone proves joint participation only. |
| `cost_minor` and `currency` | Nonnegative minor units summed once per event in one three-letter currency. |
| `window_start_ms`, `window_end_ms` | Completions per hour within a declared half-open observation window. Provide a complete population including readiness within the window. |
| Window, `resource`, start and `capacity` | Declared constant slots per resource. Utilization divides processing time by slot-time. Busy time is the union of occupied intervals. A peak above capacity flags a conflict. |

A strictly earlier start and an end at or before the next start establish
precedence. The graph retains only immediate predecessors per object.
State transitions follow those edges. Positive intersections count as
parallel pairs. A repeated activity requires an earlier completed occurrence
on that object. The variant digest encodes the activity-labelled interval
order. Display layers can coincide for distinct variants. Long paths show
their digest and size. Neither object counts across activities nor transition
counts across participants are additive event totals.

Use `required: "A,B"`, `expected: "A>B,B>C"` and `no_rework` to check observed
traces. Requirements apply per object within the selected population.
A partial window can miss a prerequisite. Use closed cohorts for whole-trace
claims. The activity wait threshold `wait_limit_ms` and resource load
threshold `utilization_limit` produce bottleneck candidates. With a positive
`horizon_ms` up to one window long, the model extrapolates linearly from
the two half-window load averages at their midpoints. It clips negative
predictions at zero. This conditional estimate assumes stable capacity and
a continuing trend. Evaluate it against later observations before acting.

The discovery score is diagnostic occurrences per event and can exceed one.
Axis selection favors concentration of processing and wait durations with
support. Apply the standard discovery axes, including H3 and time windows.
Overlapping slices describe separate populations. To trigger a direct
consumer on active live findings, enable `params.investigate` on the detector
and retain its direct native sink. No diagnostic establishes causality.

### Check a timing calculation

Consider a joint event with two participants ready at 10 and 14 ms, a
recorded event readiness of 16 ms, a start at 19 ms and a finish at 27 ms.
Its participant spread is 4 ms, its observed wait is 3 ms and its processing
span is 8 ms. It contributes one completion and two participations. The
2 ms between the last participant readiness and the event readiness remain
unattributed. Without event readiness the wait is unavailable.

If a second event uses the same resource from 24 to 30 ms, the processing
sum is 14 ms, busy time is 11 ms and peak occupancy is two. Over a 40 ms
window with two declared slots, utilization is 14 / 80, or 17.5%. With
one declared slot, the overlapping service intervals flag a capacity
conflict even though average utilization is below 100%.

## Reuse signed evidence

The root carries named scalar tables. Empty tables are absent. Nodes expose
numeric summaries. An independent algorithm can supply its own detector
and tables through the same contracts. See the [plugin template](../../../platform/plugin_sdk/README.md#process-templates)
and [discovery lifecycle](../../../platform/vision/automatic-discovery.md).

Save a table to [linked analytics](linked-analytics.md) or project fields
such as `activity=@table.activities.activity` and
`volume=@table.activities.events` from the same signed run. Sum volume to
count occurrences. A row count measures distinct activities. Use independent
sources for distinct grains. Saved boards reference the producer and results.
For a child use `alias=@table.<node>.activities.events`, replacing `<node>`
with the exact 32-character lowercase hexadecimal node key. A source must
stay on one node and table. Missing nodes never fall back to the root.
Gateway checks the actor, publication, event and input rights again on read.

For Amarth, add the following selection inside the causal block's pinned
`params.partition_input`. Use a root or detailed child key and original runs of the same
series in chronological order. Each run contributes one observation at the
recorded observation time with its event identity.

```yaml
measurement:
  table: summary
  columns: [events, processing_ms]
```

Only single-row tables with exact numeric columns qualify. Gateway removes
unselected table data before forwarding the selected measurements.
Amarth still requires enough distinct populated time buckets and its own identification
assumptions. Replays, missing measurements and revoked evidence fail closed.

## Scale and validation

One admitted snapshot is limited to 16,384 rows and 1.5 MiB. An occurrence
may link up to 32 objects. The implementation charges frontier comparisons
against a 262,144 work budget per slice. The root supports up to 16 tables
of 512 rows and 32 columns each, subject to the tighter escaped transfer
budget. Oversized evidence fails the request. When a complete sibling set
cannot fit, discovery retains the parent and reports truncation. Reuse
requires an unchanged authorized scope, implementation, configuration,
sample and path. Ranking is recomputed. Rejected splits never enter the
reusable cut.

For larger populations, use `ObjectCentricProcess.batches(plan, components,
rows=3000)` with an iterable of complete, already admitted `Snapshot`
components. The iterator checks unique event IDs and disjoint object sets
across components. It packs rows subject to the 1.5 MiB limit and bounds
the identity index to 262,144 keys. Dispatch each resulting snapshot as
an independent job. Publish any combined totals only after the input is
exhausted and every job has succeeded. Keep each connected component
together and never split one trace to meet a size limit. Sum event counts only across disjoint scopes.
Combine variant counts by digest. Shared resource peaks, queue maxima and
utilizations require their own complete time scope. A connected component
that exceeds admission needs a different decomposition or implementation.

The [BuildBuddy replay](https://app.buildbuddy.io/invocation/f3ec130c-1968-46d5-bdb2-7008b9a52dc2)
of the [pinned Helpdesk XES log](https://github.com/pm4py/pm4py-core/blob/035cf45457d4b6f66d0324111a2350a6fd52ae06/tests/input_data/helpdesk.xes.gz)
covered 21,348 completions and 4,580 cases in eight closed batches. It found
14 activities and 246 variants. In that run the full calculation took
914 ms in aggregate (126 ms median batch), followed by 333 ms for exact
in-memory replay. Network access, XES decoding, batch admission and deployment are excluded.
The benchmark verifies complete counts, transfer sizes, replay equality
and absence of unsupported processing and wait metrics. Run
`//machine-learning/galadril-inference/benchmarks:process_runtime` on BuildBuddy.
The separate `//tests/e2e:process_intelligence_test` measures live upload
and permission operations, checks signed ESKG evidence, opens Studio, saves
a dashboard and verifies revocation.

The projection draws on qualified event-object links in
[OCEL 2.0](https://www.ocel-standard.org/2.0/ocel20_specification.pdf)
and the distinction between synchronization and waiting in
[OPerA](https://arxiv.org/abs/2204.10662). [PM4Py](https://github.com/process-intelligence-solutions/pm4py/blob/release/docs/source/api.rst)
also supports object-centric directly-follows graphs and Petri nets.
This method checks explicit trace rules over observed intervals. Full OCEL
interchange, token replay and Petri-net alignment require separate adapters
or methods. GOL remains the authoritative data model.
