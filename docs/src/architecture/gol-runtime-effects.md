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

For a worker effect, Gateway pins a SpiceDB revision and uses it for
the pinned and active contract routes, including retained receipt reads.
When provisioning writes are attempted, the final pass obtains a fresh
revision and checks the retained union, proposals and effects together.
Raw and stored resources have their own live authorities. There is no
atomic cross-service snapshot. A denied read selection clears partial
dependency checks even at an unchanged label. A label change revalidates
the retained history. Reusing an archive or its static routes cannot
substitute for a permission check on an instance. A new ordinary permit
requires at least its full 30-second lifetime after evidence storage.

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

## Registry upgrade

Registry binds the deployment revision, including the ordered scalar copy
contracts, to the GOLC v2 knowledge and nominal floor profile. The contract fingerprint
is SHA-256 over ASCII `galadril.gol.knowledge.golc2.v1`, one zero byte and
the typed configuration serialized by the shared serializer. Registry
and Gateway compute the same profile at startup. Compilation approvals
bind this fingerprint. Catalog entries with an old publication remain
visible to authorized editors as `unapproved` with their compare-and-swap
generation. They cannot serve as new bindings, resolver transfers,
publication dependencies or approved runtime generations. This check is independent of the GOLC wire version.
Authenticated archives produced under the older profile still contain their
original inferred labels. Upgrading a reader cannot repair them.

Before switching readers, drain old attempts, recompile the approved sources,
review all changed labels and publish new generations under the new authority.
Rebind consuming releases and revalidate durable histories and checkpoint
dependencies against the active contracts. An old generation alone cannot
admit a new effect. Quarantine incompatible evidence for review. Do not
rewrite its original pins or grant fallback access on a failed check.

## Bounded provenance graphs

A worker accumulates the set union of the input history, previously signed
dependencies and the read prerequisites of both contracts. If a later
generation adds B as a prerequisite of A, a computation that revalidates
A retains B at the input revision even after a third generation removes
that edge. Exact duplicates already collapse.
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

## Inline and detached evidence

Without a page store the original graph limit remains 4,096 bindings plus
distinct target entries. The old inline encoding accepts 128 KiB of JSON
before compression and at most 64 KiB of signed token. No prefix, summary
or hash can replace an unresolved dependency.

Mount a private persistent volume at `/var/lib/galadril/evidence` (or
`/evidence` for E2E), shared by all issuing and reading Gateway replicas.
Set `GOL_EVIDENCE_DIRECTORY` to that exact literal. Other values, including
aliases, relative paths and trailing separators, fail startup.
Use a case-sensitive filesystem with atomic hard links and durable file
and directory sync. Provision mode 0700 owned by the service user, storage
encryption and an enforced byte and inode quota. Only the Gateway may write
this volume. A replica without the volume cannot recover detached proofs.
The E2E environment provisions a named private volume. Production requires
explicit provisioning. No automatic deletion is safe without a complete
index of live, durable and in-flight roots. Back up the volume with the
journal. Keep old keys and pages for recovery, and halt issuance before
a rollback to an older reader.

With a volume, large receipts, stage checkpoints and native baselines use
[GOLP v1](https://github.com/Aeluin-Technologies/GOL/blob/aebe92f9320ba064c392c303b94651576a4e4e52/docs/provenance-pages.md).
Non-lineage value receipts still require at most 4,096 obligations. The
extended graph variant permits at most 16,384 concrete checks, 8 MiB of
expanded strings and 8 MiB of serialized evidence. The graph retains
binding, revision and route identities exactly. Expanded duplicates,
invalid edges and capacity breaches fail closed. Admission checks the
deduplicated union before extending history. Issuance independently checks
serialization and storage capacity.

Gateway stores pages before issuing a token. The existing domain-specific
HMAC covers a zero byte, ASCII GOLR, byte 1, the complete JSON SHA-256 and
the ordered manifest. Page scope includes the expected tenant, envelope
digest and use (value, checkpoint or native). Changing any revision changes
the digest. A page may be shared within an identical scope. Loading checks
the HMAC before any page access, then verifies each address, the full digest
and the original typed binding before live authorization. No permission
decision is stored. The output batch reserves at most 8 MiB of encoded
envelopes before publication. Reads share a cumulative 16 MiB budget
including the second selection pass. These are separate from graph
expansion bounds.

The adapter admits 16 concurrent filesystem operations and serializes
publication under an exclusive directory lock per tenant. The filesystem
must honor this lock across replicas. Each manifest requires one scan of
the tenant directory plus linear work in its payload. The limit of 32,768
pages of at most 32 KiB bounds stored page contents to 1 GiB per tenant,
excluding metadata and temporary files. Repeated addresses reserve one
page, conflicting bytes fail. Under the lock, subsequent writers reclaim
abandoned staging files only. A failed operation returns no partial batch
but can leave published orphan pages. Track available space and stop new
issuance before capacity runs out. Recovery of live references and safe
garbage collection require a separate durable root index.

The formal set model covers exact interning, isolation under distinct scopes
and prefix reconstruction given exact verified pages. Cryptographic integrity,
directory controls, complete evidence collection, authority freshness and
commit fencing remain host assumptions. No proof covers distributed
noninterference or availability.

## Conservative limits

Cross-owner traversals without authoritative instance bindings, opaque shared
native state without complete provenance, and executable action requests are
refused. A source channel or caller assertion cannot reclassify that state.
Mixed-classification compound writes can be refused after the conservative batch
join; this boundary does not prove independent dependencies between those writes.

This documents the worker boundary, not completion of all service migration.
The final workspace build and interservice E2E acceptance remain separate checks.
