# Information flow in the scientific deployment

The two tenants run the same topology with different pinned GOL modules.
Follow the [acquisition and Bronze audit](BRONZE-IFC.md) through inference,
the effects below through LI-ESKG, then [discovery and analytics](AMARTH-IFC.md).
The [Registry assessment](REGISTRY-IFC.md) separates predictable conflicts
from runtime evidence. Consult the [incident record](OPERATIONS.md) for
what was actually observed. A code path in this audit is not a successful
execution.

## Authority and calculation boundaries

The initial information is **Restricted with no compartments**, abbreviated
R below. The operator assigns that floor to each science group. The general
context floor is Public with no compartments. Neither floor narrows purpose
or destination. An allowed use still needs its own destination, purpose,
relationships, Cedar decision and live execution binding. In the
[host configuration](../tests/e2e/fixtures/gol-authorities.json) all six
destinations below are internal. Their ceilings are Restricted with Legal
and Mailbox memberships. Neither membership becomes a dependency solely
because a principal or destination can accept it.

The original profile gave the scientific symbols and fields a Public
baseline. Under the [scientific fixture](../tests/e2e/environment.py) every
symbol and field of the two modules has floor R. Both modules describe
one input group of homogeneous sensitivity. Every persisted row in this
experiment reveals at least the existence of a measurement, even when its
display label is constant. The operator also protects module metadata.
This choice cannot be generalized to mixed-sensitivity modules or used
as a rule for promoting failed destinations. The
[compilation tests](science/models/publication_test.rs) check both modules,
their fields, policy control inputs and the sink purpose inventory.
Compiled control flow is Public with no policy resource fields. This does
not remove data-dependent branches, receipt flows or runtime controls.

[Gateway admission](../services/gateway/src/application/usecases/gol/host.rs)
binds the actor and execution lease to the tenant, source, pipeline,
revision, block and GOL generation. A different live generation requires
both pinned and current checks. The host checks retained dependencies and
rechecks publication before release. [SpiceDB grants](../services/gateway/src/application/usecases/gol/spicedb/decision.rs)
require a nonempty checked revision. Ordinary live grants use full
consistency. Candidate selection fixes a single revision and requires
equality on exact-snapshot reads. A snapshot probe cannot grant access.
No token or signed value belongs in the diagnostics.

## Effects from resolution to graph commit

The bounds below assume the original measurement and no stricter prior
input. A signed value or control dependency can raise them. The destination
and purpose refer to the actual effect. A command lease is insufficient
for every row in the table.

| Operation and bound | Destination / purpose | Data dependencies | Control and release checks |
| --- | --- | --- | --- |
| Describe bound symbols, at least R in the corrected profile | browser / ontology_exploration | Bound symbol and field metadata, current and pinned archive | Host metadata projection and live actor context. Metadata can affect a decision even without reading a row. |
| Read each candidate IdentityPrototype, at least R | identity_state / identity_resolution | Signed tenant-local ID, observation key, modality, embedding and spatial evidence | [Candidate discovery](../platform/vision/src/galadril_vision/connectors/postgres/vector.py) limits the catalogue and checks receipt, producer, revision and dependencies before scoring. The visibility mask affects the choice. Empty catalogue means no candidate read. |
| Transfer for identity computation, at least R | identity_compute / identity_resolution | Input embedding, admitted candidates and optional spatial evidence | [LICORNE](../platform/vision/src/galadril_vision/identity/licorne.py) requests the [state symbol](../platform/ontology/src/galadril_ontology/runtime.py), IdentityPrototype. The transfer encloses the lifetime of the native computation. Shared unproven native ledgers are refused. |
| Conditional IdentityPrototype write, at least R | identity_state / identity_resolution | Measurement vector, selected identity, modality, observation key and spatial fields | Only a selected identity absent from the confirmed candidates needs publication. Recheck catalogue under lock, validate fresh proposal, issue receipt, reauthorize at fenced commit. Without a new prototype the commit instead rechecks transfer. |
| Publish result, lineage and next command, at least R | kafka / pipeline_dispatch | Admitted record and resolved output | [Rust publication](../platform/vision/rust/src/application/worker/service/publication.rs) makes separate releases. The successor needs an authenticated handoff to its own execution scope. |
| Write Measurement, at least R | eskg / persistence | Kind, exact sample index and coordinate from the admitted row | First effect of the [sink batch](../platform/vision/src/galadril_vision/compute/tasks.py). Exact unsigned decimal JSON representation required. |
| Write Subject, at least R | eskg / persistence | Business value and resolved entity identifier | Entity existence and identity selection depend on the input. The label alone cannot establish independence. |
| Write ObservationEdge, at least R | eskg / persistence | Entity and event endpoints, edge type, modality and decision evidence | Endpoint and tenant bindings, resolution branch and [structural proposal](../platform/vision/src/galadril_vision/connectors/postgres/graph.py). |
| Write ObservationState, at least R | eskg / persistence | Tenant, subject, event, observation time, model, scalar names and values, resolution metadata | Includes inference and selection controls. Value and state have distinct signed provenance. |
| Write ObservationEmbedding when present, at least R | eskg / persistence | Padded measurement vector, subject, event, model and identity metadata | The scientific encoder supplies a vector. [Vector storage](../platform/vision/src/galadril_vision/connectors/postgres/vector.py) binds its ID and metadata. No approved indexed profile is inferred from this measurement. |

The [sink](../platform/vision/src/galadril_vision/compute/tasks.py) requests
the batch before writing any graph rows. Gateway checks each proposed
instance, invariant, projected fields, schema and business rule. Observable
commit status also requires read permission on the written targets. The
host joins those requirements, including field controls, into the outcome
before the final effect checks. It signs ordered receipts only after
dependency and provenance checks. Graph and vector adapters reauthorize
structural writes. The database transaction also depends on the fence,
identity binding and outbox. A prototype committed earlier is outside
this transaction. Its presence does not prove a graph commit.

## Where a restriction might propagate too far

1. A shared Bronze object supplies common validation and source provenance.
   Distinct command IDs alone do not prove independent observations.
2. Candidate selection includes the consequences of observable filtering.
   [Gateway](../services/gateway/src/application/usecases/gol/host.rs)
   rechecks dependencies when a receipt raises the current flow, then
   revisits accepted reads if the selection epoch changed. A denied value
   cannot be silently treated as a fresh public input.
3. A multi-effect outcome can couple writes through a common success bit.
   Test independent releases with disjoint authenticated inputs before
   concluding a dependency is spurious. Splitting a transaction solely to
   obtain authorization would change the observable result.
4. The fallback Restricted plus Legal and Mailbox applies to opaque causal
   state without provenance and fails closed. It does not describe the
   first prototype or authorize reuse of an unverified analytical cache.

The cold-write reproducer removes prior candidates and earlier graph
effects. The measurement itself determines the vector. These facts explain
the original denial without assuming a global propagation bug. The later
proposal failure needs a separate wire-contract test. No evidence here
supports weakening No Write Down, clearing an existing calculation or
changing the GOL engine.
