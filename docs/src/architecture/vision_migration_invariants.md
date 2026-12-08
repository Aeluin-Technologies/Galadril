# Vision migration invariants

This reference anchors migration checks to the behavior at PR #195
(`75c12e1ef`). The existing Bazel targets exercise the Python baseline and
shared services. Each corresponding Rust check must run through the Vision
service or its production application entry point before cutover.

## Authority and ownership

| Boundary | Behavior at PR #195 | Rust acceptance criterion |
| --- | --- | --- |
| Registry to Vision | The discovery loop groups server-returned publications by tenant, pipeline and immutable revision. It joins the old consumer before starting its replacement. The executor snapshots step definitions and verifies the execution identity, step ID, step type and source scope before binding GOL or invoking a handler. [Discovery][discovery] · [Step admission][admission] | Resolve a complete route from the trusted publication. Operator configuration supplies any local example explicitly. Reject a route whose claimed tenant, revision, source, step or resource class disagrees with the transport or publication. |
| Intake to Kafka ingress | The decoder requires a Confluent-framed Avro message and complete, unambiguous pipeline identity headers. Normalization binds the supplied opaque admission to the exact source object. Broker producer identity and topic ACLs are deployment assumptions to verify. [Decoder][codec] · [Normalization][normalization] · [Deployment boundary][authorization] | Bind the source path and payload tenant to the broker envelope. Retain Gateway's source and lineage validation. Route failures must prevent dispatch. |
| Vision to Gateway | Gateway authenticates the worker endpoint. A worker resumes a signed handoff scoped to the tenant, source, pipeline, revision, recipient block and command ID. The host verifies the worker, checks the pinned lease scope, rechecks retained dependencies and consults live SpiceDB for effects. Read batches use a fresh relationship revision and keep the authorization scope through scoring. Archive policy checks include Cedar and IFC. [Worker endpoint][endpoint] · [Resume][resume] · [Effect permit][effect] · [Archive policy][policy] · [Scoring][scoring] | Keep Gateway as the GOL authority. Attach active admission to an exact invocation. Permit-bound I/O must finish inside its effect scope. Require a signed handoff for successors and validate scope for every worker result, including a durable result. |
| Command delivery and replay | The consumer checks the loaded route and resource topic. The handler resumes lineage and obtains a live state decision before accessing the ledger. Completed replays validate result scope and repeat guarded releases with stable message keys without dispatching compute. The broker write is awaited inside the live GOL scope. [Consumer][consumer] · [Replay][replay] · [Release][release] · [Result scope][result] | Acknowledge only after the outcome and required release work are recoverable as configured. A denial or unavailable authority prevents unauthorized lookup and release, including on redelivery. A transient publication failure after durable completion must recover without rerunning compute. |
| PostgreSQL and outbox | Pool startup checks the app role. Tenant operations install transaction-local `app.tenant_id`. Forced RLS uses both `USING` and `WITH CHECK`. The sink commits events, entity state, embeddings and relationship outbox updates in one transaction under a GOL permit. The outbox lease checks the claimed row version. [Pool][pool] · [RLS][rls] · [Sink transaction][sink] · [Outbox lease][outbox] | Preserve tenant context on every checkout and mutation. Use a scoped maintenance role for the outbox. Preserve atomic domain writes and authorization events, including rollback on a partial batch failure. |
| LI-ESKG | Compatible routes share one resolver owner per tenant, and configuration requires one actor replica when identity resolution is enabled. The native calculation owns its generation and drains inside the GOL permit. Candidate ranking uses authorized signed prototypes. The writer confirms all catalogue revisions under the tenant-and-modality advisory lock before committing. [Route owner][identity-owner] · [Replicas][replicas] · [Native lifecycle][native] · [Scoring][scoring] · [Confirmation][confirmation] | Keep one allocator owner per tenant across worker generations. A change to the candidate catalogue invalidates the previous decision. A draining generation retains ownership until native termination is verified. |

## Lease and worker supervision

The Python execution ledger claims work that is new, failed or past its lease
deadline. Completion and failure updates select the idempotency key and running
state. The Rust ledger needs a distinct fence for every acquisition, including
reacquisition of the same broker delivery attempt. Verify the fence at the
boundary that commits a durable mutation or release. A check on ledger
completion alone cannot guard earlier effects. Preserve stable idempotency keys
for replay. [Claim and finalization][ledger] · [Command key][key]

The inference adapter keeps its admission slot until the native call exits,
including after repeated cancellation. Apply the same rule to the Rust worker
boundary. A request identifier is local to a driver session, and each worker
generation needs an identifier that remains distinct across controller
restarts. Treat loss of the driver, loss of a response after dispatch and an
unknown status as uncertain termination. Retain the generation's reservations
until a trusted backend confirms the invocation has finished or the generation
has ceased. A ready worker alone establishes liveness. Ray actor handles and
object references carry no GOL authority. [Native inference drain][drain]

## Conformance cases

Run the same service-level acceptance cases for Local, Ray Managed and
Distributed. Keep the existing shared service tests active during migration.

| Scenario | Durable state and expected recovery | Baseline evidence |
| --- | --- | --- |
| Unloaded revision, mismatched tenant or resource, invalid source | No ledger claim, handler dispatch or protected release. | `//platform/vision/tests:test_pipeline_storage`, `//platform/vision/tests/application:test_execution`, `//platform/vision/tests/security:kafka_security_pipeline_test` |
| State admission denied or unavailable, including for a completed result | The ledger and broker remain untouched. Reattempt the state decision on redelivery. | `//platform/vision/tests/streaming:test_streaming_handlers` |
| Admission valid but release permission changes, or publication fails partway | Preserve the completed result. Resume through Gateway on replay and reauthorize each protected release. Keep deterministic successor IDs and skip redispatch. | `//platform/vision/tests/streaming:test_streaming_handlers`, `//services/gateway:gol_effect_scope_test`, `//services/gateway:gol_receipts_test` |
| Claim expires while an old worker is live | A later claim owns a new fence. A stale completion cannot publish or mutate. The old generation retains its worker budget until termination is established. | Rust fault-injection conformance required. |
| Crash during a sink batch or an outbox lease | Roll back partial sink writes and outbox rows together. An expired outbox claimant cannot acknowledge the new lease. Check the tenant boundary again when reusing pooled connections. | `//platform/vision/tests/postgres:test_eskg_contract_e2e`, `//platform/vision/tests/authz:test_outbox_postgres`, `//tests/e2e:pipeline_lifecycle_test` |
| Candidate catalogue changes during identity resolution or native work is cancelled | Recompute against a freshly authorized catalogue. Drain the original native generation under its permit and prevent a competing allocator from advancing. | `//platform/vision/tests/postgres:test_vector`, `//platform/vision/tests/identity:test_licorne`, `//tests/e2e:pipeline_lifecycle_test` |

Run `//platform/vision/tests/security:authorization_defense_in_depth` for the
cross-service baseline. Verify namespace policies, Kafka ACLs and worker
credentials separately on each deployed topology. The tests listed here
identify the existing verification entry points and the expected migration
behavior. They carry no assertion about the current validation run.

[discovery]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/main.py#L115-L161
[admission]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/application/execution.py#L107-L184
[codec]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/streaming/codec.py#L85-L195
[normalization]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/connectors/kafka/schemas.py#L406-L429
[authorization]: authorization.md
[endpoint]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/services/gateway/src/adapters/inbound/gol.rs#L22-L94
[resume]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/services/gateway/src/application/usecases/gol/host.rs#L335-L377
[effect]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/services/gateway/src/application/usecases/gol/host.rs#L1330-L1432
[policy]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/services/gateway/src/application/usecases/gol/host.rs#L2073-L2125
[scoring]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/connectors/postgres/vector.py#L577-L643
[consumer]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/streaming/app.py#L647-L693
[replay]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/streaming/handlers.py#L377-L475
[release]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/streaming/security.py#L128-L163
[result]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/streaming/handlers.py#L712-L724
[pool]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/connectors/postgres/client.py#L172-L190
[rls]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/connectors/postgres/sql/001_security.sql#L3-L39
[sink]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/compute/tasks.py#L1143-L1199
[outbox]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/connectors/authz/outbox.py#L345-L367
[identity-owner]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/adapters/builtin.py#L50-L85
[replicas]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/common/config.py#L369-L379
[native]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/identity/licorne.py#L460-L527
[confirmation]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/compute/tasks.py#L152-L229
[ledger]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/pipeline/ledger.py#L45-L164
[key]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/pipeline/src/galadril_pipeline/events.py#L78-L93
[drain]: https://github.com/Aeluin-Technologies/Galadril/blob/75c12e1efaa0346146b4b1599bd18f92df558e54/platform/vision/src/galadril_vision/adapters/inference.py#L36-L76
