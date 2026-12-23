# GOL worker effect boundary

Gateway admits a calculation only after authenticated upload authorization. Its
input is bound to the final immutable raw-object key, the staged ETag and trusted
S3 metadata. The source channel's deployment floor initializes `current_label`;
IAM clearance is only its ceiling. Missing channel approvals deny admission.
Interactive MFA is not inferred from device trust or renewed by a worker request.

An opaque admission retains one computation through fan-out, retries and block
changes. Registry supplies the exact published pipeline/block binding. An open
reader keeps its generation; a calculation cannot silently substitute another
generation of the same package or dependency.

## Actual I/O

A worker submits its complete effect batch before opening the transaction or
external call. Gateway holds the calculation's exclusion guard from admission
until completion. Every host path that can observe an input acquires the same
guard. All batch inputs and outcome labels are joined before checking writes, so
a later read cannot invalidate an earlier public-write precheck.

The Python protected scope encloses the actual SQL transaction, Kafka publication
or HTTP stream. A nested operation can reuse an outer scope only when its entire
operation, target, destination, purpose, instance and proposed value already occur
in the admitted batch. It cannot extend that batch or reenter the host lock.

Failure, cancellation or an expired 30-second permit invalidates the calculation
before releasing its guard. This does not roll back an effect already committed
by another system. It prevents an uncertain outcome from continuing in a fresh,
lower-labeled context. Admissions expire after 15 minutes and are process-local;
Gateway restarts or routing to a different replica fail closed. Resumable
cross-replica calculation state is not implemented.

## Revocation and values

Every new effect rechecks current IAM, raw-source ownership/version, pipeline
permission, the complete retained dependency set, and the active GOL security
contract. A cached or filtered projection cannot erase old dependencies.

HMAC receipts bind tenant, logical type, instance, generation, source revision,
complete JSON value, IFC flow and original dependency obligations. They attest
provenance, never an authorization decision. Reading a receipt still requires
current permissions and destination checks. The separate deployment signing key
is required; it is not derived from public ontology fingerprints.

New instance grants use source-scoped identifiers and an atomic SpiceDB
`MUST_NOT_MATCH` precondition. Existing relationships are never touched, including
when ingestion retries after revocation. Resolved shared identities retain their
own grants. Typed ingestion values must remain immutable on replay; generic
instance patching needs authoritative current state and is not implemented here.

## Bounded provenance graphs

A worker accumulates the set union of the input history, previously signed
dependencies and pinned read prerequisites. Exact duplicates already collapse.
Reading the same fields on another instance or revision adds new obligations.
A diamond in the derivation graph repeats the shared ancestors in separate
receipts, even when the in-memory union contains just one copy. Selecting a
subset of fields or changing the active ontology cannot discard old inputs.

The [receipt codec](../../../services/gateway/src/application/usecases/gol/receipts.rs)
keeps the existing flat and grouped wire formats readable. Through 4,096
obligations issuance uses the existing grouped format. Larger closures need
a lineage-bearing value or handoff, a stage checkpoint or a Native baseline.
Each binding selects exactly one ordered vector of target indices and retains
ontology, instance, revision and operation. Equal vectors share a node by
exact content comparison. A binding cannot point at another binding. The
root HMAC authenticates all nodes, edges and strings with the original
scope and purpose. The immutable wire graph expands into the original ordered
set before permission checks. Its local indices have no meaning outside that
receipt. Older readers fail closed on this variant. Upgrade readers together
before issuing large histories and keep a compatible reader for recovery.

The graph budget charges each binding and each target entry in each distinct
vector, up to 4,096. A separate work bound permits up to 16,384 concrete
checks and 8 MiB of expanded string contents per factored closure. These
are admission limits, not allocations or a latency guarantee. A Cartesian
product of tiny tables cannot induce unbounded work. Invalid indices, empty
routes and duplicate expanded tuples fail closed. The worker checks the
deduplicated union under its history lock. A capacity refusal invalidates
the admission and leaves its previous history unchanged. Issuance independently
enforces 128 KiB of JSON and 64 KiB for the signed token. No prefix, summary
or hash can substitute for an unresolved dependency.

The graph reduces repeated route storage within one receipt. Across receipts
storage and transmission still sum over the encoded histories. A tenant-scoped
content-addressed store could share immutable subgraphs between receipts.
That design would need domain-separated canonical hashes, create-only writes,
a tenant-bound authenticated root, bounded verified traversal, availability
during replay and garbage collection pinned to every durable proof. Missing
nodes would deny access. The inline graph avoids a new availability dependency
and keeps recovery self-contained. Neither design removes the need to check
each concrete route under fresh authority. Permission decisions cannot be
cached by node identity.

Potential Verus lemmas for a pure model include exact expansion after
interning, rank descent from binding to vector to string, associative and
idempotent union, unchanged history on refusal, and conservation of the
obligation set under arbitrary batch partitioning for successful admissions.
Admission success itself need not be partition invariant because intermediate
sets can have more distinct vectors. Model a permit as requiring every member
of the expanded set plus the current IFC checks. A revoked member must
invalidate that premise. HMAC, serialization, clock, authority freshness and
storage integrity require explicit external assumptions. These are proof
obligations, with no machine-checked proof claimed here.

## Conservative limits

Cross-owner traversals without authoritative instance bindings, opaque shared
native state without complete provenance, and executable action requests are
refused. A source channel or caller assertion cannot reclassify that state.
Mixed-classification compound writes can be refused after the conservative batch
join; this boundary does not prove independent dependencies between those writes.

This documents the worker boundary, not completion of all service migration.
The final workspace build and interservice E2E acceptance remain separate checks.
