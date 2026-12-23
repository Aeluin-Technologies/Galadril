# Scientific discovery from LI-ESKG to analytics

This source audit covers the disposable [scientific scenario](../tests/e2e/test_scientific.py)
and its [outcome checks](../tests/e2e/scientific/outcomes.py). Only the
`local` and `ray` challenges call `collect_outcome` and dispatch discovery.
The `single`, `compare` and `denial` probes stop upstream. The
[recorded cold prototype refusal](OPERATIONS.md) occurred at
`identity_state / identity_resolution` before discovery. It supplies no
evidence of an Amarth decision.

## Authority and scope

The [operational publication](science/models/authoring.py) binds
`debug_tenant` to `science.machine` with outcome `MEASUREMENT.x59`, and
`isolated_e2e_tenant` to `science.river` with outcome `MEASUREMENT.x0`.
Each lane has its own revision of `observations`. Symbol names below refer
to the lane's [module](science/models/measurements.gol). Both use
`infer → resolve → sink`. The on-demand `discover` step has no automatic
predecessor. The test explicitly dispatches it after checking the event.

* **R** means Restricted with no compartments. **P** means Public with no
  compartments. Neither floor narrows purpose or destination. The
  [runtime](../tests/e2e/fixtures/gol-runtime.json) starts at P. The
  [environment](../tests/e2e/environment.py) sets both science ingress floors
  to R and adds R module floors under `galadril.gol.e2e_science` 1.0.0.
  The denial control retains the original P baseline for both modules
  while retaining R ingress.
* **R+LM** means Restricted with Legal and Mailbox. It is the
  [internal destination clearance](../tests/e2e/fixtures/gol-authorities.json)
  for every route below. The clearance does not add either compartment
  to the data. The shared-state floor also carries both, but the Gateway's
  opaque causal-state branch fails closed. It does not describe the
  typed, signed state read below. Acquisition purpose `benchmark` does
  not replace any of the GOL purposes.
* R in the table denotes the **configured minimum** for the positive
  fixture, not an observed effective label. A write to an R target can
  still fail if a dependency contributes even one additional compartment.
  The [flow rules](../platform/ontology/rust/src/authorization/flow.rs)
  and [computation](../platform/ontology/rust/src/authorization/computation.rs)
  take the higher classification, union compartments and intersect route
  restrictions. The write target must dominate the computation and both
  must allow the route. An R+LM sink alone cannot satisfy that invariant.

## Effects in execution order

The [publication grants](../tests/e2e/scientific/provision.py) and the
[Vision step contract](../platform/vision/rust/src/application/gol/service/contract.rs)
are prerequisites. The [Gateway host](../services/gateway/src/application/usecases/gol/host.rs)
checks operations against the subject, tenant, relationship permissions,
Cedar and the pinned and active authorities. The fixture Cedar policy
accepts UTC hours 0 through 23 and declares no Cedar field inputs.
A successful permission check cannot override information flow.

| Effect and minimum | Destination / purpose, ceiling | Data and control dependencies | Evidence and possible stop |
| --- | --- | --- | --- |
| Sink writes, R | `eskg / persistence`, R+LM | Resolved identity and model output determine `Subject`, `Measurement`, `ObservationEdge`, `ObservationState` and applicable `ObservationEmbedding` writes. Their proposals and accessed fields enter the checks. | The [graph adapter](../platform/vision/src/galadril_vision/connectors/postgres/graph.py) stores event `gol_*` and state `gol_state_*` envelopes. Missing event or MEASUREMENT state evidence blocks the fixture. The upstream prototype receipt cannot substitute for either. |
| Event snapshot read, R | `browser / ontology_exploration`, R+LM | The authenticated owner requests the first persisted event's ID, kind and coordinate. Selection and projection must match the captured row. | Gateway admission and the snapshot checks must pass before dispatch. The test's direct database inspection grants no access. |
| Resume, describe and transfer `Measurement`, R | Metadata `browser / ontology_exploration`, then `kafka / pipeline_dispatch`, R+LM | The completed sink record, tenant, revision, raw source key, event receipt, correlation and step bind the command. Schema access contributes control dependencies. | [Dispatch](../tests/e2e/clients.py) resumes with the write receipt under a separate dispatch ID. It requires a distinct handoff receipt bound to the discover command, sends under permit and reports success or failure. Wrong lineage, generation, missing receipt or refused completion fails the path. |
| Read existing `CausalRun` if present, R | `causal_state / causal_analysis`, R+LM | Signed cache key, target and status control reuse. Tenant, generation, occurrence, window and outcome affect lookup. | The [runner](../platform/vision/src/galadril_vision/causal/runner.py) requires a live lease and reauthorizes the stored instance and proposal. A valid success reports `skipped / cache_hit`. A malformed or mismatched entry cannot be treated as an ordinary miss. |
| Read each `ObservationState`, R | `causal_state / causal_analysis`, R+LM | Signed tenant, entity, event, state type and time bind selection. Confidence, scalar names and values supply numeric observations when present. Window membership and row counts control the result. | Each read uses the stored symbol, ID, receipt and proposal. Only admitted fields enter the projection. Scope or time mismatch, malformed scalar arrays, excessive rows or exhausted provenance budget can stop collection. |
| Write `CausalRun`, R | `causal_state / causal_analysis`, R+LM | Cache key, target, window, counts, status and estimates depend on admitted evidence and the analysis branch. Empty or unsupported slices and handled analysis failures have separate result paths. | A signed summary is persisted in `causal_runs`. A skipped or failed summary still requires write authorization and cannot qualify as a successful analysis. A competing success triggers reauthorization. |
| Write each derived `CausalLink`, R | `eskg / causal_analysis`, R+LM | Source and target features determine tenant-scoped variable identities. Link evidence and any matching effect estimate supply `CAUSES` properties. The inference ID binds the cache key. | One receipt per link in the same permit and transaction as the summary. Zero links is valid. A refused link, missing receipt, lost fence or failed transaction prevents a complete publication. |
| Release `CausalRun` summary, R | `browser / ontology_exploration`, R+LM | The requesting user's entity access, run provenance, original dependencies, release fields and current policy all matter, even for a two-count chart. | [Causal admission](../services/gateway/src/application/usecases/causal.rs) requires `View` on `entity_state`, matching target, cache key and successful status. [Analytical admission](../services/gateway/src/application/usecases/gol/host/sources/analytics/admission.rs) binds signed evidence and the analytical symbol before projection. A worker permit cannot authorize the browser. |

## What enters the computation

The [scientific worker](../platform/vision/scientific_worker/galadril_scientific_worker/causal_step.py)
requires the admitted record and an execution fence. A supplied schedule
must match the command occurrence. The runner checks tenant and lease,
rounds the offset-aware occurrence down to a second and uses the inclusive
preceding 15 minutes. This is operational time. The offline river settings
do not apply. The v7 cache key includes the tenant, GOL generation, target,
window, bucket, analysis settings and limits. It does not commit to the
exact state rows, new payload digest or command correlation. A cache hit
therefore cannot prove that new measurements were analyzed.

On a miss, `k_min = k_max = 0` selects only the first resolved entity.
The SQL lookup orders tenant-scoped states and requests one extra row to
detect overflow. A live lease gates lookup. The receipt checks follow
lookup and precede use of projected values. Earlier batches in this
tenant's window can contribute. Event IDs come from states. This branch
does not traverse neighbors, load graph events or embeddings, add presence
links, or run a partition or investigation. The computation calls
`AmarthRouter(strict_dag=True).analyze_observation_window` inside Vision.
It has no separate Amarth sink or independent grant.

The host joins signed input flow and the control and data labels for
the root, fields, invariants and observed accesses. It checks pinned and
current descriptors when they differ. Metadata descriptions retain
schema dependencies. Read prerequisites retain ontology, target, instance,
source revision and operation even if the contract later changes. A
read-only batch does not mint a fresh write receipt. Outputs carry the
resulting flow and dependency history. Release rechecks the signed
provenance under the reader's current context. It verifies tenant, instance,
value and symbol, joins receipt flow with the context floor, enforces the
actor's clearance and rechecks every dependency, root and release field. A SQL predicate, an absent
row or a raw count is a logical input to control flow. This audit finds
no separate signed receipt for each such predicate or absence.

## Capacity and proof boundaries

* The runner caps states and distinct events at 1,024 each. It splits
  reads at 64 effects or a 144 KiB batching threshold. The host retains
  dependencies across those batches. With up to eight projected fields
  plus a root per state, the old flat limit failed during the
  [instrumented GitHub run](OPERATIONS.md#independent-restart-failures).
  The [bounded graph](../docs/src/architecture/gol-runtime-effects.md#bounded-provenance-graphs)
  shares identical target vectors while preserving every concrete check.
  The graph, verification, JSON and token limits can still reject a closure
  before the row limit.
* Publication reserves the cache key before the permit. The initial
  batch must fit one summary and at most 63 links. The runner budgets
  20 seconds inside the 30-second permit. The tenant transaction includes
  the cache update, graph writes and fenced result. A cache race can
  finish as a hit without new links.
* `read_causal_state` correlates the completed command with the stored
  successful run. `_check_window` checks the rolling population, unique
  events, single entity and inclusion of the selected event exactly once.
  Presence of a receipt in SQL is a witness only. Gateway verifies it.
* The causal dashboard asks for `observation_count` and `causal_links`
  and aggregates `max(samples)`. The release also covers cache key, target,
  status, validated effects, counterfactual readiness, effect sizes,
  confidence scores, lags, p-values, q-values, stabilities and
  counterfactual flags. The [projection](../services/gateway/src/application/usecases/gol/host/sources/analytics.rs)
  includes evidence in its snapshot identity. The fixture queries by
  entity and compares counts. Equal counts do not independently establish
  that the selected cache key equals the command's key. This projection
  does not read individual graph links.
* Isolation requires a forbidden foreign snapshot between stable owner
  reads. That response alone does not identify a denying rule. The
  [Studio check](../tests/e2e/scientific/studio.py) saves the event
  definition. Neither that check nor a positive observation count proves
  causal chart rendering, nonzero links or scientific accuracy.
