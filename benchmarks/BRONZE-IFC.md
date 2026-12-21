# Scientific acquisition, Bronze and the Vision inference handoff

The scientific observer consumes **Restricted observations with no compartments**.
This follows from the deployed group floor and the actual data dependency.
The source transfer remains Restricted even under the original authority where
the scientific symbol defaults to Public. A successful Kafka transfer says
nothing about permission to write a prototype.

This is a source audit of the disposable [two-tenant test](../tests/e2e/test_scientific.py#L45)
through the publication of the successor of `infer`. The two sides reuse
`observations`, `samples`, group `science`, HTTP connection `feed`, selection
`batch` and the local symbol name `Subject`. They differ in tenant, publication,
ontology, model, acquisition credentials and worker. The [fixture](../tests/e2e/scientific/acquire.py#L45)
and [publication builder](science/models/authoring.py#L48) fix these bindings.

| Tenant | Worker | Transfer symbol | Observer |
| --- | --- | --- | --- |
| `debug_tenant` | `science_left` | `science.machine::Subject` | `science_machine` |
| `isolated_e2e_tenant` | `science_right` | `science.river::Subject` | `science_river` |

## Reading the labels

* **P** means Public with no compartments. **R** means Restricted with no
  compartments. Both have unrestricted destination and purpose sets in the
  [runtime floors](../tests/e2e/fixtures/gol-runtime.json). The fixture adds
  **R** to each [tenant's science ingress](../tests/e2e/environment.py#L816).
  The source policy separately requires purpose `benchmark`, classification
  `restricted`, one day of declared retention and a 1 MiB maximum. The policy
  permits intervals from 30 seconds. The source requests 86,400 seconds.
  The declared retention period alone does not demonstrate object expiry.
* The [scientific authority](../tests/e2e/environment.py#L596) adds **R** floors
  for both modules. The [denial control](../tests/e2e/environment.py#L764)
  retains the original **P** baseline for them. Both keep the same ingress
  floors. In the tables, **S** is this static scientific floor, **R** or **P**
  respectively. A module floor can raise metadata independently of a row read.
* The [authority](../tests/e2e/fixtures/gol-authorities.json) admits
  `browser / ontology_exploration` and `kafka / pipeline_dispatch` at
  Restricted with Legal and Mailbox capacity. Neither membership becomes a
  dependency by virtue of that capacity. The configured shared-state floor
  carries both compartments. Its [opaque causal-state branch](../services/gateway/src/application/usecases/gol/host.rs#L2498)
  is outside this path. No inference step here uses an external LLM sink.
* Labels below are the expected inputs and joins on this path, assuming
  unchanged pins and no additional observations. They are not per-request
  telemetry. The [decision kernel](../platform/ontology/rust/src/authorization/decision.rs#L349)
  observes context and descriptor control dependencies, checks clearance,
  relationships and Cedar, then checks [the resulting label against the sink](../platform/ontology/rust/src/authorization/decision.rs#L684).
  The actor's maximum clearance is a ceiling. It does not initialize the
  computation. The [compiled-profile evidence](OPERATIONS.md) reports Public
  control flows for these declarations. [Transfer compilation](../platform/ontology/rust/src/authorization/compiler.rs#L622)
  retains Read obligations and requires distinct transfer relationship and
  Cedar bindings. An independent authorization check can still fail.

## From the projected snapshot to a durable raw object

| Effect | Label, destination and purpose | Data and control dependencies | Evidence and possible stops |
| --- | --- | --- | --- |
| [Freeze and expose the input](../tests/e2e/test_scientific.py#L45) | Source classified R by the operator. Private loopback HTTP for `benchmark`. No GOL execution context yet. | A checked 256-row projection supplies a selected slice. [Encoding](science/transport/batches.py#L16) preserves index, coordinate and channel strings as JSON in CSV `content,encoding`. The [peer](../tests/e2e/scientific/peer.py#L14) checks the exact request and bearer. | Projection digest and envelope digest cover different bytes. Wrong projection, malformed coordinates, oversize envelope or wrong credential prevent the intended read. A digest conveys no permission. |
| [Create, validate and test a source](../tests/e2e/scientific/gateway.py#L291) | Metadata `Describe` starts with P context and observes the permitted schema at S through `browser / ontology_exploration`. The source classification check requires R independently. | [Gateway](../services/gateway/src/application/usecases/sources.rs#L239) verifies the user, tenant Manage and Ingest for administration, owner Ingest for background use, [pipeline Execute](../services/gateway/src/application/usecases/gol/ingestion.rs#L546), grant, group and exact published route. [Binding](../services/gateway/src/application/usecases/gol/ingestion.rs#L412) checks active provenance and passes no data operation to `check_destination`. | Registry head and generation fence mutations. Stale publication, matching ambiguity, inaccessible schema or an insufficient [group floor](../services/gateway/src/application/usecases/gol/ingestion.rs#L185) blocks the pin. The document-specific `registry / persistence` write branch cannot be inferred from this metadata check. |
| [Lease and read](../services/gateway/src/application/usecases/source_worker.rs#L221) | Private worker read under the R source grant for `benchmark`. Signed control requests go to Gateway. | [Worker authentication](../services/gateway/src/adapters/inbound/graphql/acquisition.rs), assigned tenant, replica, source version, lease token, probe flag and current owner authorization constrain the [HTTP reader](../services/intake/acquisition/web/Web.java#L43). | [Finish](../services/gateway/src/application/usecases/source_worker.rs#L320) accepts an observation only on active success with nonempty bounded bytes and matching SHA-256. A successful probe returns no identity or bytes. `ready` proves no capture. Stale lease, revoked owner or mismatched digest prevents this capture. |
| [Reserve and stage](../services/gateway/src/application/usecases/uploads.rs#L562) | R-classified bytes to private staging, still under the source grant. No runtime transfer receipt. | [Reservation](../services/gateway/src/application/usecases/uploads.rs#L253) derives the retry identity from tenant, acquisition ID, version, revision and observation identity. File, checksum, owner, group, route and publication must match. | Audited staging request and journal ticket. Changed bytes, conflicting reservation, failed staging or lost authorization can stop the attempt. A signed acquisition response is separate from Bronze settlement. |
| [Inspect and promote](../services/gateway/src/application/usecases/uploads.rs#L988) | Raw object under the tenant's science prefix. [Marker issuance](../services/gateway/src/application/usecases/gol/host.rs#L503) checks R joined with P against the actor ceiling. | Staged revision, inspection, current source guard, expiry and exact destination constrain finalization. Gateway revalidates the route and installs tenant, group and owner relationships. | Opaque marker in object metadata, marker hash in journal, promoted ETag and admission state. During promotion the marker cannot open a worker calculation. Failed inspection, changed revision or failed finalization prevents normal admission. A promoted object alone is insufficient. |

## From a notification to the inference successor

| Effect | Label, destination and purpose | Data and control dependencies | Evidence and possible stops |
| --- | --- | --- | --- |
| [Intake READ](../services/gateway/src/application/usecases/uploads.rs#L1152) | [Source Transfer](../services/gateway/src/application/usecases/gol/host.rs#L378) to `kafka / pipeline_dispatch` on Subject. R joined with P and S stays R. | Gateway checks journal and object scope, owner, issuer, delegation, original marker, ETag, size, media type, digest, attempt, current source, refreshed facts without interactive MFA, permissions and immutable route. Raw View, live archive and source-scoped instance authorization precede dispatch. | Read reservation and a [signed delivery locator](../services/gateway/src/application/usecases/gol/host.rs#L538) bound to tenant, object and delegation. The journal stores its hash. This is separate from the process-local worker admission. A competing attempt or recovering promotion can require retry. Refusal yields no usable grant. |
| [Prepare rows](../platform/ingestion/bronze/README.md) | R data under the read pin. The conditional object read and local transformation add no independent GOL destination. | Rust verifies the pinned Registry route, conditional download, checksum, structured input and schema identity. Contents and ordering influence row values and count. Validation of the complete batch controls whether any frame can be sent. | Prepared immutable frames. Invalid preparation takes the `REJECTED` confirmation path. A malformed row can prevent sibling delivery. Unavailable data or publication requires retry. |
| [PUBLISH and PUBLISHED](../services/intake/src/main/kotlin/galadril/intake/application/Ingest.kt#L69) | R to `<tenant>.raw.samples`, still `kafka / pipeline_dispatch`. | Gateway repeats dispatch checks on confirmations. Camel checks the route per frame and refreshes the grant at the start of each 32-record window or after one second. The [delivery MAC](../platform/ingestion/delivery/lib.rs) binds wire data to its publication. | Kafka acknowledgments and journal completion are separate. A denied permit stops further sends. A timeout or uncertain acknowledgment can leave a published prefix and cause replay. A settled input can also represent denial. |
| [Vision ingress](../platform/vision/rust/src/adapters/kafka/ingress.rs#L333) | R data and a delivery locator on the raw topic. | Verify delivery, Confluent schema, complete Avro datum, tenant, topic, source and catalogue. Resolve the published transfer target. | A normalized row yields an entry command awaiting authorization. Invalid frame, unknown route, or absent transfer target can prevent a command. An offset commit alone cannot distinguish rejection from success. |
| [Redeem the locator](../services/gateway/src/application/usecases/gol/host/delivery.rs#L105) when Vision opens the entry calculation | R from the approved group floor joined with P. Gateway rechecks dispatch to `kafka / pipeline_dispatch`. Worker metadata uses `browser / ontology_exploration`, with S observed on top of R. | The [journal](../services/gateway/src/application/ports/upload_journal.rs#L73) matches entry scope, token and immutable context. The [source guard](../services/gateway/src/application/usecases/uploads.rs#L94) rechecks the [active generation](../services/gateway/src/application/usecases/source_worker.rs#L83). Gateway re-resolves the exact route with current hour and no interactive MFA. [Opening the lease](../services/gateway/src/application/usecases/gol/host.rs#L1055) retains Describe dependencies for returned symbols and fields. | Only Publishing or Published can restore the [local admission](../services/gateway/src/application/usecases/gol/host.rs#L555), bound to raw identity and ETag with a retained Read dependency. Pending means unavailable. A retired delivery cannot mint a new admission. Downstream blocks require their own lineage. |
| [Release the entry command](../platform/vision/rust/src/adapters/kafka/ingress.rs#L758) | R, Subject Transfer to `kafka / pipeline_dispatch`, recipient `infer`. | The [scientific entry rule](../platform/vision/rust/src/domain/publication.rs#L454) requires a command input digest and a configured handoff issuer. Gateway scopes the command to tenant, pipeline, revision, block, raw path, target and recipient event. | The [publication gate](../platform/vision/rust/src/application/gol/service.rs#L735) needs a fresh transfer permit and a lineage receipt. The command carries lineage in place of its admission. A missing proof blocks release. Confirmed rejection and uncertain broker completion have distinct settlement paths. |
| [Admit and execute infer](../platform/vision/rust/src/application/worker/service.rs#L303) | Resumed receipt flow joined with P remains R. The selected scientific process runs the bound observer, with no separate external transfer requested by this model. | Exact input verification precedes completed-ledger lookup. [Resume](../services/gateway/src/application/usecases/gol/host.rs#L743) retains dependencies. [Worker verification](../services/gateway/src/application/usecases/gol/host.rs#L1361) checks live identity, journal, raw HEAD, checksum, owner, marker, raw View and pipeline Execute. A fresh claim requires admitted scope and [execution contract](../platform/vision/rust/src/application/worker/service.rs#L726). | A stale proof, lost raw access, expired admission, changed publication, incompatible binding or concurrent claim can block execution. A completed command can use controlled replay. A calculation lease does not prove that the model ran. |
| [Publish inference results and successor](../platform/vision/rust/src/application/worker/service/publication.rs#L151) | R, Subject Transfer to `kafka / pipeline_dispatch`. The next command targets `resolve`. | [Inline inference](../platform/vision/src/galadril_vision/adapters/builtin.py#L244) passes the row to the [observer](science/models/observer.py#L45). Presence, numeric type and finite magnitude affect the embedding. Numeric values supply scalar evidence. Index and coordinate enter the event. Invalid values can suppress success. The result also retains the input record. | Result, completion lineage and successor have separate releases. The successor requires a [recipient-bound lineage receipt](../services/gateway/src/application/usecases/gol/host.rs#L2850) carrying flow, dependencies and origin. Ordinary releases without a write or handoff require no such receipt. A source transfer can proceed without an existing stored-value receipt under the [source-specific rule](../services/gateway/src/application/usecases/gol/host.rs#L2403). This grants no subsequent identity-state write. |

## What the fixture can establish

The [journal probe](../tests/e2e/scientific/outcomes.py#L74) requires one
matching ticket by tenant, group, immutable route and acquisition generation,
the expected checksum, a valid raw key, `published` and a 32-byte delivery
hash. It checks the hash length. It does not independently reconstruct or
authenticate the live admission. The [execution probe](../tests/e2e/scientific/outcomes.py#L472)
checks downstream ledger evidence separately. The [recorded comparisons](OPERATIONS.md)
locate the original prototype refusal after inference. They do not expose
every intermediate label or certify every retry.

The admission originates at **object** granularity. Each scientific entry
has its own command commitment, yet batch validation and the raw object
revision remain shared dependencies. That distinction matters when reasoning
about an independent calculation. This fixture demonstrates a direct
measurement dependency in the embedding. It supplies no proof that every
metadata dependency is minimal, that another computation accessed a given
channel, or that a successful transfer authorizes later persistence.
