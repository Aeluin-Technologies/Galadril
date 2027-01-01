# Plugin GOL sources

The official plugins ship bounded `.gol` source files. Their manifests contain package
identity/version, source paths, capability requirements and optional editor binding
metadata. The catalog transports `files: [{path, text}]`; it contains no JSON
ontology graph. Python neither parses GOL nor resolves imports or inheritance.
Registry uses the shared Rust compiler to validate and publish these sources.
Imports use explicit module aliases to avoid collisions between local labels and
imported type names. Local permissions are `read_access` and `write_access` because
`read` and `write` are reserved GOL words; their external bindings remain `read`
and `write`.

Law 0.5.0 owns the shared modules `law.core`, `law.filings`, `law.arguments`,
`law.evidence` and `law.litigation`. They and the three French modules use
GOL version 0.10.0. The optional `law.correspondence` 1.4.0 integration
requires Utils 1.1.0. Both French distributions pin Law 0.5.0 exactly.
`contentieux_administratif` publishes
`law.administratif`. `contentieux_judiciaire` publishes `law.judiciaire`
and `law.penal`. Legal fields use the Restricted classification and the
Legal compartment. Authenticated identities remain external to those types.

Utils provides `communication.people`, `communication.content`,
`documents.attachments`, `communication.threads` and `communication.mail`. Its
Instant import is an explicit registered external contract, `gal.time.Instant`
version 1.0.0. Sender/to/cc/bcc mapping slots and address role metadata are plugin
editor hints, not authorization policies or another ontology model. Changing a
mapping requires editing and validating GOL through Registry. Bcc visibility must
also be enforced by the admitted security profile; editor metadata grants no access.

Capability contracts use canonical selectors such as
`communication.mail::Message`. Source-level imports pin module versions. Only
Registry resolves those imports and records compiled generation dependencies.
Install and publish Law dependencies before their importing packages. Registry
returns a dependency-unavailable diagnostic when an approved module/version is
missing; the Python catalog does not fetch or flatten those modules.

## Tenant installation

The deployed Scribe inventory serves packages discovered by
`PluginRegistry.ontology_packages()` over its private `/plugin-ontologies`
route. Previously, Gateway could fetch that inventory but none of the public
GOL operations consumed it. `golOntologies` reads the tenant source catalog
from Registry. A package that has never been installed has no lakeFS revision
to list and no generation for RustFS or IFC to disclose.

| Operation or field | Meaning |
| --- | --- |
| `golOntologyPackages` | Operator-deployed packages visible to callers with tenant creation permission and the source-authoring clearance. Returns names and package/plugin versions. |
| `installGolOntologyPackage` | Creates a draft from the selected deployment version and records its origin in the tenant's immutable lakeFS history. Repeating an install with the same origin and source bytes reuses the workspace. Supplying the current revision allows an explicit update from the same plugin when the installed base sources remain intact. |
| `golOntologies` | Tenant-installed or tenant-authored workspaces that pass live disclosure. An active generation and its source revision identify publication independently of the current draft. |

The dashboard offers installation to authorized authors and opens the resulting
draft in the standard GOL editor. The same authorization, validation and
publication workflow applies to all installed drafts. The standard pipeline
editor can bind a published generation after its independent authorization
checks. Start a fresh installation with `law.core`, `law.filings`,
`law.arguments`, `law.evidence` and `law.litigation`, in that order.
Publish each selected specialist module after its dependencies. Install
and publish the Utils mail package, including `communication.delivery`,
before enabling `law.correspondence`.

Installation takes place on explicit request from a tenant administrator.
Gateway establishes the tenant parent relationship before the initial source
commit. That relationship derives authority from the tenant and assigns no
personal ownership. Registry serializes tenant mutations and checks source
digests. An explicit update preserves the tenant's catalog name, rejects
customized sources and keeps previous revisions and generations addressable.
The existing authoring route
cannot accept browser-supplied provenance. Existing source records deserialize
with empty origin. Existing generations and ESKG evidence keep their immutable
references. A tenant can retire an ontology through the existing
dependency-checked deletion workflow.

Operator deployment controls package availability. Set
`GALADRIL_PLUGIN_ALLOWLIST` on each plugin-discovering workload to a
comma-separated list of packaged plugin IDs. The default `*` discovers all
packaged manifests, and an empty value discovers none. Restart the affected
workloads after changing the deployment inventory and stop any disabled
plugin-specific workers. The package catalog follows the new inventory.
Tenant-authored revisions, published artifacts and their evidence are retained.
Automated tenant activation, identity revocation and draining in-flight work
remain separate lifecycle work.

## Transition from earlier packages

Use independent installations for the current and historical fixtures.
The distribution name changed from `recours_contentieux_administratif` to
`contentieux_administratif`. Its historical execution context, capabilities
and installation ID confer no access to the renamed application.

| Historical module | New module |
| --- | --- |
| `law.socle` | `law.core` |
| `law.ecritures` | `law.filings` |
| `law.moyens` | `law.arguments` |
| `law.preuves` | `law.evidence` |
| `law.contentieux` | `law.litigation` |

The host and E2E authority profiles at 1.0.3 replace the old module names
without aliases. Each new name owns itself and has the same Restricted
classification and Legal compartment. Correspondence additionally requires
Mailbox. The complete profile participates in the GOLC fingerprint. Keep
historical archives, receipts and grants with their original profile. They
cannot be used as approved generations under the new authority. Follow
[Registry upgrade](gol-runtime-effects.md#registry-upgrade) before changing
an existing configuration, including unrelated publications that share the
profile. The linked instance migration service requires the same ontology
identity and cannot move an instance to a differently named module.
Follow the [reviewed migration procedure](https://github.com/Aeluin-Technologies/plugins/blob/e047a807864fd1f3b8b93c77cb4f99c278a4cf8c/migration/README.md)
for authorized synthetic fixtures.
Never rewrite a historical pin, reassign a grant or reuse a permission after
a failed source, generation or instance check.

Earlier drafts of `law.administratif`, `law.judiciaire` and `law.penal`
can carry the previous `law` or administrative distribution origin. Registry's
[package upgrade check](../../../platform/registry/src/domain/gol/source.rs)
requires the same plugin identity and an untouched package digest. A new
distribution with the same ontology ID cannot take over a prior draft.

Before changing any generation, inventory the active pins, approved
dependencies, customized sources, affected records, assertions and links.
Preserve an authorized baseline and reconcile pending edits with the
tenant's authors. First update the shared Law modules in dependency order.
For a previously installed specialist draft, an authorized tenant author can
review the new source against the existing draft and submit the merged source
with `saveGolOntology` and its exact expected revision. Validate, review the
dependency pins and publish through the ordinary source workflow. An edit
retains the original package origin. Future changes require tenant review
as well. There is no automatic transfer of package ownership. Keep the
original data intact if publication or an authorization check fails.

A new deployment can install the specialist package directly. Neither path
moves workspace data, delegates grants or recovers a different installation
identity. Use the [linked migration workflow](plugin-migrations.md) for
reviewed heads within the same authorized namespace. Verify record counts,
revisions, assertions and links against the inventory and inspect denials.
Cross-installation copies remain outside this workflow.

## Versioned domain contracts

The specialist Law packages represent filing revisions and claims, arguments attributed to their
authors, allegations, evidence assessments and judicial findings. A procedural
event records the underlying document, the observed instant when known and
the recording instant. Notifications carry separate dispatch and receipt
evidence. Deadline assessments keep their assumptions and the verified
versions of normative sources. The administrative plugin uses
`law.core` 0.10.0 as its Studio workspace. Each procedural receipt
binds the case, proceeding and recipient. A linked response keeps its original
request. The announced and actual hearing times, advance notice of the public
rapporteur's position, oral conclusions and operative part of the judgment
remain distinct. An instruction proposal stays in a private assessment until
the owner selects the requests for a draft. The native renderer receives
only the reviewed public fields.

Invariants check positive filing revisions and
nonempty evidence spans on positive page numbers. Representation belongs to
a participation in a particular proceeding.

Utils package 1.1.0 adds mailbox-local occurrences, IMAP synchronization
checkpoints, observed correspondents, reply drafts and delivery receipts.
Occurrences refer to a logical message and retain a reference to the original
object. The GOL invariants reject zero UIDVALIDITY and zero message UIDs.
Mailbox-local values require the Mailbox compartment and owner-bound access.
The existing message and Bcc contracts retain their module version and
authority pins. The email extractor produces exact GOL UTC instants for message
dates with a verified offset. The new occurrence, checkpoint and reply
contracts can be validated through GOLC. Existing runtime producers still
persist those workflows through their current store APIs.

`law.correspondence` is an optional package with a declared Utils plugin
version and imports pinned to the GOL modules it uses. It links a case to
an authorized mailbox occurrence and optional attachment, allegation or
argument through references. The stored link has both Legal and Mailbox
compartments. Law's other packages remain available without Utils. Registry
still requires the exact published, authorized GOL dependencies to compile
the integration package.

## Linked proceedings in an authorized workspace

A link is a reviewed claim about two independent records. Law 0.10.0 uses
a directed ProceedingLink, references to evidence, and separate private
WorkDocument and JoinderReview records. These records use the existing
plugin APIs. No edge writes a SpiceDB relationship. Select the same
installation and project for both proceedings. Each participant needs a
current grant on every endpoint and each attached document. Resolve a
representative through Appearance in the specific proceeding.

Studio reads the visible Proceedings for an exact docket query and submits
versioned proposals and reviews through commitPluginInstance. It shows
working documents separately from the production register. Loading a working
document for search creates a new context and file scope. Local display
state expires on access invalidation. An empty result discloses no foreign
match count. The owner-side Workspace API also supports signal matching and
dual-session review of an opaque locator. A worker cannot delegate a session.

### Authorization boundaries

1. Gateway starts a GOL admission with a fully consistent SpiceDB probe. The
   returned revision is opaque. Reuse an answer only at that exact revision
   and within that admission. A new request must obtain a fresh snapshot.
   A client's stale consent, instance revision or file fingerprint is
   insufficient. The test probe independently checks the lower bound of
   a deletion using the write response's ZedToken and at_least_as_fresh.
2. Scope search before candidate ranking and check the same linked document
   set again before returning hits. Never expand a legal link transitively.
   Resolve original records again on selection, service review and rendering.
   A transfer decision is independent of permission to consult a document.
3. A reference remains dependent on its original. An Exhibit retained under
   an independent authorization has a distinct Library identity, an approved
   public title, a production receipt, a local party and a local number.
   Keep the mapping and private rationale on the restricted work record.
   Verify the original, copy and filing receipt before matching. Recording
   service requires a distinct receipt and local recipients. These operations
   do not submit a document or send a notice.
4. Selection.appendices requires an exact record revision. Draft entries
   require an approved title and the draft stage. An independently filed copy
   uses its own title. Never use a private title as a public fallback.
   Treat conflicting numbers and ambiguous historical producers as review
   failures. Revalidate the inventory before printing. Optimistic revision
   checks on one record do not serialize simultaneous drafts on other rows.

Use the remote pleading_projection_test for actual Gateway, SpiceDB, GOL,
Library and synthetic Scribe checks. The browser test uses a stubbed release.
It checks rendering and refresh behavior independently of server enforcement.
A test receipt establishes an application transition only. Verify the legal
significance of the underlying document independently.

## Pipeline resource actions

The registered capability parameter schema can declare
`x-galadril-resource-binding` version 1. A binding names the resource class
and chooses the `select`, `decide`, or `execute` operation. The selected
capability version is required in authored pipelines. Gateway resolves binding
metadata from the live deployment catalog when handling a trusted connector
request. It checks pipeline authorization and the deployed revision before
returning a resource selection. A chain with an unavailable step returns no
external action policy, so a missing decision cannot silently become an
automatic send. The connector still owns its account grants, decision ledger,
approvals, idempotency and external effect.

The source editor uses `x-galadril-match-pattern` to substitute an escaped
resource selector into a declared pattern. The plugin owns the pattern, the
account configuration constraints and the delivery modes accepted by its
capabilities. The native email bridge and email-specific UI controls still use
the existing private Utils API. Pipelines with previously unpinned external
capabilities must be republished with explicit versions.

# Runtime consumption

Vision opens `/internal/gol/runtime` through the configured trusted Gateway
endpoint. A dedicated opaque admission, minted at an authenticated workload
boundary, is required in addition to tenant, pipeline revision and block identity.
Kafka attributes and caller-supplied classifications cannot create admissions.
Gateway finalization replaces source metadata with `authz-gol-admission`. Intake
transports it in the dedicated Avro Authz field; Vision removes it from ordinary
record payloads and passes it only in the command admission field. Runtime requests
also bind `sourceObjectId` to `raw:` plus the exact S3 key, preserving percent
encoding. A mismatch with Intake's trusted resource is rejected. Missing admission
fails closed. The response contains authorized symbol descriptors
and JSON Schema projections pinned to one generation, never full source or IR.

The Python `galadril_ontology` package contains transport DTOs and an HTTP client.
It has no semantic ontology model, compiler, import resolver, storage reader, or
security decision engine. An active scope retains an opaque server calculation;
a ContextVar is transport plumbing and proves no isolation. The Gateway retains
IFC provenance across related steps and rechecks live policies before effects.

ESKG keeps its existing Entity/Event/State and structural relation vocabulary.
Business classifications record module, exact version, source revision, generation,
symbol selector and GOL kind. Entity and Event refer to GOL entities; State refers
to a GOL field. Existing evidence cannot be relabeled by a later generation.
The database sink requires explicit `gol_symbol_key`, `gol_event_symbol_key`,
`gol_edge_symbol_key`, `gol_entity_state_symbol_key`, and `gol_embedding_symbol_key`
parameters. Each item supplies an explicit `gol_value`; the record supplies its
event `gol_value`. Utils emits typed Person and Message values alongside ESKG
metadata. The sink submits every exact value for trusted host validation and fresh
effect admission before opening its database client. Proposals are bounded to
128 KiB. Unknown invariants remain a host validation refusal. Generic inference
adapters must provide an explicit mapping instead of guessing ontology fields.

Eru derives extraction vocabulary solely from the authorized projection. Binary
relation extraction uses explicitly named `source` and `target` roles; it never
infers direction from reference order. Unsupported n-ary relations are excluded
from that binary extraction vocabulary. Scribe receives data-only projections:
server context handles and admissions never enter model prompts. Evidence memory
requires transfer permission before inference and write permission before storage.

# Verification boundaries

Python unit tests check source transport, bounds, immutable generation references,
missing admissions, revocation and the absence of sensitive sink effects after a
refusal. They do not substitute for the shared Rust semantic/security tests or
interservice tests with the real authorization and storage engines. In particular,
a JSON Schema or an extraction vocabulary proves neither business invariants nor
permission to execute an action or ingest a proposed instance.

Evidence indexing requires `gol_derived_symbol_key` identifying an authorized
derived declaration whose value shape is `{source_id, facts}`. Facts contain
`subject`, `predicate`, and `object`; the host must validate the declared contract
and applicable invariants. Missing or incompatible contracts refuse persistence.
Index metadata retains generation/source/context provenance separately from the
business value. This does not constitute a transaction spanning Gateway and SQL;
the server conservatively retains the effect destination label before returning
a receipt, including failed outcomes.

# Effect and release provenance

The Gateway–Vision channel additionally requires an operator-owned 32-byte worker
credential at `GOL_WORKER_KEY_PATH`. It is distinct from job admission and receipt
signing keys. Gateway verifies the unique worker header before parsing a request;
a browser holding a job handle cannot act as the dispatcher. Plugins and browser
containers do not receive this file. The Vision client reads the bounded file for
each call so key rotation is not an indefinite cached grant.

Every actual write supplies its exact business proposal and logical instance ID.
An `allowed` response without a signed receipt is insufficient for persistence.
ESKG stores `gol_value` and `gol_receipt` as system provenance, separate from
business fields. The signature binds the instance, target, generation, source
revision, value digest and information-flow restrictions. A receipt establishes
integrity and provenance; it does not replace fresh authorization. Context handles,
admissions and receipts must be removed before public serialization or prompts.

New receipts group field obligations by ontology, instance, revision and
operation. The signed representation retains every logical dependency and is
limited to 4,096 dependencies and 64 KiB on the worker transport. Gateway
continues to read earlier signed receipts and rechecks their original obligations.

Shared vector, identity and causal state require `gol_state_symbol_key`; derived
writes additionally require `gol_derived_symbol_key`. Missing routes refuse I/O
before a SQL transaction or native mutation. When native state lacks complete
permission provenance, a conservative classification floor is necessary but does
not prove access to the underlying dependencies. Such results must remain
unreleasable unless the host establishes every required dependency.

Each pipeline step declares `gol_transfer_symbol_key` for broker release. Results,
lineage, successors, retries and dead letters each receive a fresh `transfer`
check against destination `kafka`, purpose `pipeline_dispatch`, before publication.
A cached completion retains its original admission and immutable execution tuple;
authorizing a new filtered projection cannot authorize old cached field contents.
Gateway must revalidate the calculation's entire historical dependency set,
including fields no longer present in a new projection. A refusal after durable
completion does not turn the operation into a failed execution or rerun its writes.
Malformed ingress has no verified release scope, so its raw payload and parser
errors are not copied to a quarantine topic. Cron events without a trusted source
admission are also refused; a timer is not proof of independent provenance.

The Gateway decision and SQL/Kafka effect are separate operations. A revocation
between their completion cannot be made transactionally atomic by this adapter.
The tests distinguish transport and sink-boundary unit cases from actual
interservice authorization tests. Native engine and production image verification
also require hermetic dependency builds; failing dependency construction is not a
successful E2E test and must be reported separately.

# Retained effect scopes

A permission precheck does not protect a later SQL, HTTP or Kafka operation from
concurrent changes to the calculation label. Workers use `protected_gol_effects`
for one bounded batch, or its single-effect and shared-state helpers. The host
retains the admission's exclusion gate from `begin` until the worker reports
completion after the actual I/O. Every effect and exact proposed value is checked
before that batch starts. Required write receipts are returned in the same order.
An `Allow` without a permit cannot reach a sink.

Failure or cancellation reports unsuccessful completion; missing completion and
permit expiry invalidate the admission before the host releases its gate. No
client can reset that computation. A nested adapter may reuse only an exact
previously approved effect, including operation, target, destination, purpose,
instance, proposal and receipt. It cannot extend a live batch. This exclusion
boundary protects calculation provenance; it is not a transaction spanning
SpiceDB, Gateway, PostgreSQL and Kafka.

New event and evidence-memory identities are scoped to the admitted raw source:
`gol:<sha256(sourceObjectId)>:<sha256(localId)>`. Existing resolved entity IDs
remain unchanged and require existing authority and signed provenance. A missing
permission cannot be repaired by taking ownership of an existing instance.
Memory indexing does not prune prior units whose independent deletion obligations
are not established by the write batch.
