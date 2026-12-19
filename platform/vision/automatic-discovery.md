# Automatic discovery

A detector is a versioned partition model. The pipeline declares a population,
the permissible dimensions, the scientific implementation and the limits.
Vision loads that implementation through the existing inference engine.
Registry owns publication. Gateway releases evidence under the current actor
and a signed GOL projection. The scientific decision does not use a language
model, and no detector can grant itself access or pick a downstream command.

## Publish and run

1. Follow [partitioned inference](partition-inference.md#publish-from-studio)
   to bind an input type with region, tick and reading, plus a result event.
   Keep the direct native ESKG output connected, with the three selectors
   pointing to the transfer type. Leave capability_id unset on both blocks.
2. In Studio, select **Partitioned inference**, enter the installed model
   and exact version, and enable discovery. Select a stable series name,
   ordered features, candidate axes, support floor, node budget, family
   significance level, maximum selected axes per parent and depth. The series
   represents one recurring population, including its units and sampling
   design. Use separate series or revisions for unrelated populations.
3. For a first scan replace the model and parameters of the inference block
   in that guide with the following fields. Tick is a decimal string in a
   GOL i64 row. Here the two observed tick groups label predeclared periods.
   Ensure each cell and its complement contain at least eight independent
   measurements. Use a time axis with width and stride for moving windows.

```yaml
model: galadril_inference.models.discovery.DistributionShift
ontology_required: true
params:
  gol_symbol_key: "analysis::Sample"
  gol_transfer_symbol_key: "analysis::Result"
  partition:
    version: "1.0.0"
    features: [reading]
    axes:
      - {kind: category, field: region}
      - {kind: category, field: tick}
    budget: 32
    discovery:
      series: monitoring
      max_axes: 1
      max_depth: 2
      alpha: 0.05
```

4. Save, bind every block to the ontology revision, approve, publish and
   deploy the profiles. Stream admitted snapshots on the source topic for
   continuous monitoring. Each matching event triggers one scan. For an
   on-demand scan submit the Studio run form on the deployed source. It
   sends a request with a distinct ID through the same admission path.
   Each scan uses its explicit snapshot. A stream of singleton records needs
   a historical selection to build a population.
5. Open discovery from the inference inspector or dashboard. Filter by state,
   method input scope, series or revision. Select a transition to inspect
   the sample, threshold, assumptions, features, tests and scales. Open its
   node in the result tree. A replay can change the cut for exploration
   without mutating the deployment, advancing the live series or dispatching
   a new investigation.

For scheduled snapshots configure the Studio schedule or set
`params.trigger: cron` with `params.cron: "0 * * * *"` on the discovery
step. Provision [Vision ingress](../../docs/src/architecture/vision_rust_worker.md)
with the existing causal_schedule settings and operator-issued, exact
occurrence proofs. The trusted JSON proofs array includes tenant_id,
pipeline_id, revision_id, step, scheduled_for, command_id, storage_uri,
lineage and optional target. Protect the file and restart ingress on rotation.
The proof binds a specific authorized object or manifest and UTC instant.
The worker uses the scheduled time as observation time, including on retry.
A missing proof skips that occurrence. The scheduler cannot mint authority
or enumerate sources. Trigger an event-driven deployment separately when
interactive submission is also needed.

## Select evidence and refine

Discovery and its same-symbol direct partition investigations read the
pinned source through Gateway. The worker disregards broker-supplied inline
measurements. The input bound is 1.5 MiB of projected records or one
direct array, up to 16,384 rows. A control manifest is limited to 32 KiB.
Vision checks a directly addressed partition successor against the completed
parent result in its tenant and revision ledger before acting on the payload.
The native sink uses the GOL-admitted raw object to link the new event to
its tenant and source. These links share the database transaction with the
event. The sink never restores raw access grants from a partition message.

The same [input manifest](partition-inference.md#select-persistent-inputs)
accepts raw objects, installed GOL instances, signed ESKG events, state
histories and previous pipeline results. Choose a control-file pattern
distinct from data objects. Never put grants, credentials or handles in
method settings. For example, each entry of the following shape in inputs
projects one row per evaluated comparison from a prior run. Replace the run
placeholder with a 64-digit lowercase hexadecimal digest.

```json
{
  "kind": "pipeline",
  "pipeline": "monitor",
  "step": "infer",
  "run": "<run digest>",
  "fields": ["region=@finding.key", "tick=@observed_ms", "reading=@finding.value"]
}
```

Project a scalar field such as `@finding.adjusted_p` or
`@finding.evidence.n` only when present on every selected comparison.
Missing fields fail the request. The row type remains subject to GOL
validation. Repeated projections retain multiplicity. For longitudinal
analysis do not mix both orientations of a comparison or overlapping groups
as independent samples.

The planner enumerates a bounded family before ranking the axes. It compares
a cell against the rest of its parent, including for overlapping memberships.
Active children enter a priority queue for deeper search. Full eligible
sibling sets must fit the remaining budget. Review the truncation flag and
node decisions. A skipped cell has no negative evidence. See the
[SDK contract](../../machine-learning/galadril-inference/src/galadril_inference/partition/discovery.md)
for support, memory and search limits, and the
[method guide](../../machine-learning/galadril-inference/discovery-methods.md)
for parameters, power checks, false positives and forecast evaluation.
Bonferroni covers one predeclared family. For K scheduled looks at a fixed
family, allocating a total error budget A as alpha = A/K at each look
bounds the combined family error under valid marginal tests. Do not claim
lifetime error control under unbounded monitoring. A heuristic score, a
p-value bound, a future event probability, a hypothesis and an identified
causal effect have different interpretations.

## Evidence lifecycle and investigations

The durable observation is the signed ESKG partition report. It contains
the publication revision, GOL generation, model version, plan and data
digests, axis paths, effective settings, node estimates and explicit
positive and negative decisions. Use the existing authenticated GraphQL API.

```graphql
query Timeline($pipeline: String!, $step: String!) {
  discoveryHistory(pipelineId: $pipeline, stepId: $step)
}
```

Decode each result string as JSON. Gateway considers up to 32 recent
candidate reports, verifies each release including current permissions,
deduplicates runs and orders the visible observations by command time and
run ID. It separates producers, revisions, series and stable finding keys.
The response adds event_id, history_limit and per-finding status, first_run,
previous_run and observations. A first positive opens a track. A repeated
positive is reevaluated. An explicit negative resolves an active track.
A later positive reopens it. An initial negative is inactive. Missing,
revoked, malformed and exploratory reports never count as negatives.
The visible history is reconstructed on read. Its first visible event can
change after revocation or eviction. Use partitionReports for a specific
authorized signed run and its replay lineage.

To run follow-ups, connect both the native report sink and an additional
streaming consumer directly to the detector, then enable investigation
(`params.investigate: true`). The dispatcher checks the exact serialized
report against the output and checks every decision. Direct sinks receive
each valid report. Other direct consumers receive one command per live
report with at least one active finding. This is level-triggered, including
reevaluations. Consumers execute independently of the persistence sink.
A direct partition investigation on the same GOL symbol may reuse the
source manifest via the signed handoff. Gateway reauthorizes the sources
and removes parent-specific replay choices. The follow-up has its own model,
scientific settings, output and execution ledger. For an isolated algorithm
see the [plugin SDK](../plugin_sdk/README.md#discovery-projections).

An Amarth step can investigate its configured entity when triggered.
To analyze the detected statistic itself, first persist the reports. Pin
the evidence on a causal step, with previous_runs ordered from oldest to
newest and run_id naming the last observation.

```yaml
params:
  amarth_target_outcome: monitor.value
  amarth_window_size: 32h
  bucket: 1h
  lookback: 31h
  partition_input:
    pipeline: monitor
    revision: "<published revision>"
    step: infer
    run_id: "<last run digest>"
    previous_runs: ["<earlier run digest>", "<next run digest>"]
    node: "<32-digit node key>"
    alias: monitor
    tick_unit: ms
```

Supply 31 prior runs for the hourly example. The inclusive UTC grid needs 30
to 32 real observations with the same numeric fields, one per bucket,
from the same producer and finding. The projected
series carries value and sample and reference counts. Derived thresholds,
decisions and adjusted probabilities would duplicate information. The
window, event limits and 2 MiB response limit still apply. The actual
Amarth router needs at least 30 populated samples for temporal search.
Choose a compatible bucket and analysis window. Missing decisions, tied or
decreasing times, future evidence and revoked inputs fail closed before
cache reuse. A causal analysis has its own assumptions and receipts. Check
identifiability and sampling before interpreting any estimated effect.

## Validation

- `//tests/e2e:discovery_test` publishes a GOL pipeline, submits known
  distributions, checks selective follow-ups and reads the signed timeline
  again after removing source access.
- `//front/dashboard:ui_browser_test` covers the Studio explorer and access
  changes in Chromium with the dashboard test transport.
- `//platform/vision/rust:vision_test` and
  `//platform/vision/scientific_worker:test_scientific_worker` cover timer
  admission, routing, execution and replay at their respective boundaries.
- `//platform/vision/tests/causal:test_runner` exercises the temporal router.
  `//plugins/tests:proposal_worker_test` exercises proposal handling with
  detector output.

### Recorded checks

The [BuildBuddy service run](https://app.buildbuddy.io/invocation/06bc7a11-d592-4827-8cee-3082c845c275)
passed all 23 selected targets on 2026-12-16. The discovery test took
559 seconds including provisioning and teardown. It exercised an installed
distribution detector on a published GOL graph, a conditional robust
location estimate, raw and manifest inputs and a projection of signed
findings back into the detector. Four observations produced two follow-ups.
The timeline opened, resolved and reopened the same findings. After
revocation both the original and the dependent observation disappeared.
The separate TimesFM service test took 636 seconds. Neither time is a
measure of per-observation latency.

The [Chromium checks](https://app.buildbuddy.io/invocation/111ba1f9-ac27-49c6-ae06-87d8cc112c29)
used the dashboard test transport. The Docker test used the real Gateway
and SpiceDB. [Uncached coverage](https://app.buildbuddy.io/invocation/e7a692e1-11d9-4402-b466-907631d73717)
covered 19 targets. [Source-verified measurements](https://app.buildbuddy.io/invocation/7f28f17a-5c73-4599-8097-7e41ca71afe7)
recorded 231 of 250 executable lines in the search planner and 210 of
223 in the installed detector implementations.
