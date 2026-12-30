# Galadril Vision

[Automatic discovery](automatic-discovery.md) covers detector contracts, authorized evidence, investigation routing and temporal analysis with Amarth.

See [Partitioned inference](partition-inference.md) for GOL plans, the model SDK, Studio and replay.

Galadril Vision is a real-time, multi-tenant pipeline for multimodal inference,
entity resolution, graph persistence, and causal analysis.

## Inference resource ownership

The Ray worker shares one model initialization per model and storage profile.
Cancelling a waiting command leaves the shared initialization available to
other commands. A failed initialization is evicted so a later command can
retry.

Once a prediction enters native code, Vision holds the command's admission
slot until that call exits. Cancellation discards the result and remains the
command outcome even if native execution also fails. The drain preserves the
active trace context and logs only the failure class.

The raw object adapter reuses one S3 connection on its event loop. The
connector serializes first connection and close, and publishes the client
only after its SDK context has opened. Callers drain object reads before
closing the connection.

The PostgreSQL adapter publishes its pool after connection setup and any
requested schema provisioning. Failed or cancelled setup closes the
provisional pool and disposes the migration engine. Tenant operations still
bind their RLS context inside each transaction.

## Registry-approved entity embeddings

For new inference steps use `model_requirement` with the `entity.embedding`
slot, the `embedding` capability and `params.gol_transfer_symbol_key`. Bind
the step to its ontology. Point its resolver directly at this step and the
ESKG sink directly at the resolver. Each branch selects exactly one space.

Existing `core.model.entity_embedding` publications still require their
original `params.embedding_space_id`. They resolve the same logical slot
and reject a changed space before transferring text. Migrate such a
publication to a logical step before changing its profile. Reindex existing
sources into the new space before relying on its search results.

Vision admits one bounded inline text per transfer. Gateway resolves the
tenant's approved space under a retained GOL permit before any text is sent.
Vision verifies both role fingerprints and the space fingerprint, requires the
observed encoder to match the index role, and rejects vectors outside the
native 1024-dimensional unit sphere. Only text indexing is enabled here.

The ESKG embedding declaration must admit the string fields
`embedding_profile`, `embedding_execution_id`, `model_name` and
`model_version` alongside the ordinary observation fields, plus exactly
one of `embedding_artifact_sha256` for a verified local snapshot or
`embedding_remote_identity_sha256` for a remote declaration.
The signed proposal binds these values to the vector. The space identifier
participates in the embedding row ID. Resolution binds the source entity to
the admitted tenant, source object and record, independently of space. The
sink verifies this binding. An index encoder need not be a valid query encoder,
so this operation performs no LI-ESKG inference or prototype publication.
Other resolution routes retain their configured identity matching. Native
prototypes cannot enter the Registry-backed entity search. Gateway checks
the signed pipeline ID, revision and producing resolver block before
admitting a native prototype. Rebuild historical prototypes without this
binding. Changing the published revision also starts a new candidate set.
Each profiled write requires one admitted entity, a stable event time and
the complete signed observation. A partial unique index on tenant and row ID
serializes concurrent claims. Vision compares the original vector and the
digest of every proposal before accepting a replay. An exact replay preserves
all original receipts and skips graph and outbox writes. A changed proposal
aborts the transaction. Separate indexing spaces share an existing state only
when its non-encoder evidence and business identity match.

The PostgreSQL/AGE contract test runs a published inference, resolution and
fenced sink twice with the same source. It uses isolated GOL and model broker
transports, then verifies the stored proposal, receipt, compatible query and
tenant isolation. It indexes the same source in a second space with native
identity matching enabled and verifies one entity with no identity side effects.
Rows with a conflicting model revision or originating event are excluded from
presence checks, scoring and causal observation reads by the same SQL predicate.

Migration `008_embedding_profile.sql` leaves existing rows unprofiled.
Similarity and presence queries require the approved profile. Similarity
also requires the encoder actually used for the query. A causal analysis
without an explicit, trusted approval omits vectors entirely. Its cache is
partitioned by space and never reuses a pre-migration analysis.

Run the migration in a maintenance window before deploying readers. It removes
global HNSW indexes for entity embeddings and identity prototypes, since index
construction itself compares neighboring vectors. PostgreSQL may block
concurrent writers during the change. Tenant, space and modality indexes narrow
the candidates for exact scoring. Latency can increase for large spaces.
Migration preserves source rows and existing tenant policies.
Reprocessing requires a new admitted calculation and an approved profile.

## ESKG causal analysis

Scheduled workers materialize a tenant-scoped `ObservationWindow`. For a
positive-hop graph slice, Vision applies the inclusive window end at each
hop in both directions, including intermediate hops. An Event needs a
timestamp. Its optional `observed_at` and both clocks on the link, when
present, must also be readable and no later than the cutoff. The graph
filter accepts calendar timestamps with a T separator, seconds, up to six
fractional digits and Z or a numeric ±HH:MM offset. Only Event vertices
supply these clocks. Entity and State properties can have other meanings.

An older Event may supply structural context. Measured events must also
meet the inclusive lower bound. One eligible path suffices. Distinct IDs
are ordered with C collation before each limit, so an excluded path
cannot spend a slot. The limits bound returned IDs, not database work.
This ordering can change an earlier capped sample. Traversed cache keys
include `event-cut/v1` and the entity, event and relationship counts. These
describe the projection and do not authenticate the set of paths. Old
receipts, zero-hop and standalone partition keys are unchanged.

Undated links can provide context. Late writes, overwritten properties
and separate reads prevent reconstruction of a historical snapshot.
The cutoff applies to the whole slice, not to each earlier bucket. Timestamped
relationships enter the numerical frame at the latest supplied event or
observation instant. Unknown, offset-free and out-of-slice times are excluded.
The worker excludes historical CAUSES edges from both traversal and
relationship features to avoid feeding earlier conclusions back as evidence.

The temporal router uses complete, equally spaced measured rows and excludes
packed vectors. A window that cannot support PCMCI yields a skipped run with
`insufficient_temporal_support` if no other window qualifies. A tested
window with no selected link remains a successful analysis.

On recovery, a committed temporal abstention is a terminal response. The
worker must preserve the exact skipped receipt and cache key through
checkpointing, without running the estimator again. Completion of that
command says nothing about identification or estimated effects. An
investigation requiring an estimate must still reject the abstention.
Unknown reasons, extra fields and noncanonical keys remain invalid.

Revision 13 publishes a signed CausalRun summary only. The legacy
`causal_links` column counts descriptive candidates. The confidence column
repeats the fraction of supporting windows. P and q are local to a single
analyzed window. No CAUSES edge is created. The existing fenced report bound,
receipt verification, transaction rollback and execution fence remain in
force. Link endpoints and per-window evidence stay inside Amarth. A future
publication contract must carry those records with their own permissions.

Revision 14 keeps explicit hypotheses and simulations in the signed study.
A simulated counterfactual cannot certify a model for individual decisions.
Historical entries remain unchanged and may contain eligibility flags set
from acyclicity alone. They require separate review before reuse.

## Probabilistic identity resolution

Identity resolution persists candidate evidence in PostgreSQL. Each prototype
carries its GOL value and a signed receipt. Gateway rechecks the receipt, live
resource and property permissions, Cedar conditions, and IFC obligations before
the value participates in similarity ranking. The `gol_state_symbol_key`
parameter names the prototype's declared GOL type.

Each native LI-ESKG ledger is in memory and closes after one calculation.
Durable native ledgers require provenance support and are rejected. Candidate
discovery reads the tenant and modality's indexed domain of signed prototypes.
Gateway approves bounded read batches using one fresh SpiceDB revision per
read-only decision. Gateway still checks GOL receipts, applicable Cedar
policies and IFC, and Vision scores each value inside its approved read scope.
The grant expires with that scope. Subsequent effects check live authorization.

Vision discovers, ranks and computes a proposed resolution before taking the
PostgreSQL advisory transaction lock. Under the lock, it compares the full
catalogue's row revisions and publishes only against an unchanged catalogue.
A concurrent insertion, deletion or update makes Vision rediscover and
recompute outside the lock. Configuration validation still requires
`ray.actor_replicas: 1`. A representative configuration is:

```yaml
identity_resolution:
  enabled: true
  candidate_top_k: 8
  h3_resolution: 9
  h3_ring_size: 1
  vector_similarity_midpoint: 0.85
  vector_similarity_scale: 12.0
  vector_weight: 1.0
  pipeline_probability_weight: 1.0
  candidate_log_prior: 0.0
  new_log_prior: 0.0
  noise_log_prior: -4.0
```

The bounded candidate pool currently uses up to 4096 signed prototypes. An
oversized pool refuses the operation. Existing unsigned prototypes remain
stored and are excluded from resolution. Spatial evidence comes from the
signed prototype. Unsigned identity and location joins cannot influence a
decision. Other vector query APIs retain their admission requirements.

## Identity resolution benchmarks

The standard CI lifecycle exercises the full service chain with a representative
retail and randomized-trial cohort. The separate benchmark uses the same
services and assertions with all 240 retail and 205 trial observations.

```sh
bazel test --config=ci //tests/e2e:pipeline_lifecycle_benchmark --nocache_test_results
```

Compare retail time to durable observations and to the final authorization
oracle using the elapsed times in the benchmark log. The OTLP spans
`vision.identity.sql.discover`, `vision.identity.gol.authorize`,
`vision.identity.similarity`, `vision.identity.lock.wait`, and
`vision.identity.sql.confirm` separate selection, authorization, scoring,
lock contention, and transactional confirmation.

## Architecture

```mermaid
flowchart LR
    B["Camel Quarkus Intake"] -->|"Binary CloudEvents with signed Avro frames"| K[("Kafka / Redpanda")]
    K --> I["Vision Rust ingress"]
    I -->|"Admitted commands"| C[("Kafka command topics")]
    C --> W["Vision Rust worker"]
    I -->|"Live admission"| G["Gateway GOL authority"]
    W -->|"Recheck authority"| G
    W -->|"Fenced execution"| P[("PostgreSQL / AGE / pgvector")]
    W -->|"Scientific work"| S["Local or Ray runtime"]
    S -->|"Protected effects"| G
    B -. "OTLP" .-> O["OpenTelemetry Collector"]
    I -. "OTLP" .-> O
    W -. "OTLP" .-> O
    S -. "OTLP" .-> O
```

## Observability

The [source record contract](rust/CLOUDEVENTS.md) separates W3C trace
propagation from delivery authentication and live admission. Follow the
object span through Kafka, dispatch and scientific execution. Preserve
the upstream failure occurrence when available. Never infer authorization
from a trace, command ID or a previously successful effect.

Use the existing Collector and Grafana datasources for Mimir, Tempo and
Loki. The [Intake guide](../../docs/src/operations/intake_dashboard.md)
distinguishes a completed publication from a durable Vision effect.

## Approved observations and certified knowledge

The optional `vision[knowledge]` host integration consumes
`algorithm_results` from the existing isolated proposal step. Its Bazel
target is `//platform/vision/src/galadril_vision/knowledge`. It runs in a
trusted application with a scoped [GatewayInstances client](../plugin_sdk/README.md#certified-knowledge-on-a-plugin-instance).
Keep client credentials outside the scientific and plugin workers.

```python
from galadril_plugin_sdk.knowledge import KnowledgeQuery
from galadril_vision.knowledge import certify_proposal

answer = await certify_proposal(
    client,
    vision_result,
    output_key=approved_output_key,
    approved=reviewed_commit,
    query=KnowledgeQuery(program="Paths", predicate="Reach", arguments=("A", "C")),
)
```

The host supplies an approved target identity, exact generation, revision,
request ID and complete body. The algorithm proposes only the local symbol
and body. The host validates the bounded observation field and checks exact
agreement with the approved output before committing. A second Gateway
operation performs the authorized deduction. To maintain a corrected snapshot,
pass the prior receipt as `previous_proof` alongside the next reviewed command.

A successful commit and a denied knowledge query can occur in the same call.
Reconcile an uncertain write using its original request ID and command.
A certificate describes a derivation in the selected model. It neither
confirms empirical accuracy nor grants a downstream write. This integration
does not inject conclusions into inference or causal pipelines.

The transport tests in `//platform/vision/tests/knowledge:test_knowledge`
use the production client and an in-memory HTTP transport. Live authorization,
storage and proof verification require the Gateway integration suite.

### Reviewed inference captures

An authorized host can also use `Capture.review` and `certify_capture`.
First load the complete committed inference and its original publication
through the source owner. Pin the source, model revision, quality and time
evidence in the producer's durable store. Use the inference event UUID as
the GOL request ID. Review the exact projection and target with a separate
decision. The private comparison digest covers the entire result and
approved command. Preserve the digest with that decision.

```python
from galadril_vision.knowledge import Capture, certify_capture

capture = Capture.review(await resolve_authorized_result(), reviewed_commit)
answer = await certify_capture(
    client, capture, resolve_authorized_result, proposal,
    output_key=approved_output_key,
    approved=reviewed_commit,
    query=question,
)
```

The host supplies the resolver independently of the plugin. It must load
the original durable result and reauthorize the pipeline, source and
transfer on every call. Reject a missing, superseded or unverifiable event.
The helper compares the approved pin before writing, after the commit and
before returning a conclusion. A broker message, cached callback or digest
alone cannot authorize this transfer. If revocation races with the commit,
withhold the answer and reconcile the separately committed observation.
The host owns withdrawal of previously approved disclosures. The helper
does not create a subscription or automatically convert predictions into
facts.

For the native Vision ledger use
`//platform/vision/src/galadril_vision/knowledge:postgres`. Keep the
authorization callback and the publication coordinates in the trusted
host. Use the existing tenant transaction and an independently reviewed
source path. Open a new transaction for each resolution.

```python
from galadril_vision.knowledge.postgres import read_inference

async def resolve_authorized_result():
    async with postgres.tenant_connection(review.tenant_id) as connection:
        return await read_inference(
            connection, notification,
            tenant_id=review.tenant_id,
            pipeline_id=review.pipeline_id,
            revision=review.published_revision_id,
            step=review.step,
            storage_path=review.source_path,
            authorize=review.reauthorize_transfer,
        )
```

The callback checks the same caller, publication, source, model and
destination before the query and again before disclosure. The adapter
requires active row security, an exact leased completion and a matching
native result wire and JSON audit row. It refuses ambiguous or legacy
entries, transient admissions and mismatched notifications. Never use a
maintenance role or derive a transfer grant from a Kafka message.
