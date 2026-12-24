# Plugin application data

An operator approves a versioned plugin release. Registry activates that
release for one tenant and publishes its GOL package. An authorized user
then works in a personal or project workspace with a bounded set of root entities,
relations, documents and vault slots. The [release descriptor](galadril_plugin_api.md)
contains the choices. GOL defines the fields, types, keys, participants and
invariants. Gateway does not dispatch on business names.

See [embedding profiles](embedding-profiles.md) for role compatibility,
provenance, revocation and reindexing.

## Starting an installation

1. Package a manifest, GOL source and any proposal worker. See the
   [Prism package](../../../tests/e2e/fixtures/prism/README.md) and
   [SDK contracts](../../../platform/plugin_sdk/README.md).
2. Approve the artifact and its presentation contract. Activate the exact
   release, publish the ontology and obtain the current activation revision
   and [durable installation ID](plugin-installation.md). Keep the workspace
   UUID stable across requests. Explicit recovery and compatible upgrades
   preserve the data namespace. A fresh installation isolates prior records.
3. Prepare the [authoring project and source](gol-instance-authorization.md)
   for Studio reservations, or provision each UUID independently.
   Selecting a UUID has no effect on access control.
4. Use the authorized schema to build the editor or validate a reviewed
   pipeline proposal. Configure the [vault](plugin-vault.md) separately.
   A secret must never enter a GOL body, a prompt or a diagnostic.

## Wire contract

Both operations use GraphQL variables. The JSON scalar takes and returns a
JSON string. The authenticated request provides tenant, principal and
policy context. The caller supplies four selectors and one bounded request.
Send the current activation revision. Gateway resolves the durable installation
ID from the approved release and checks it against every returned record.

```graphql
query Read($capability: String!, $version: String!, $revision: String!,
           $workspace: String!, $request: JSON!) {
  pluginContext(capabilityId: $capability, version: $version, revision: $revision,
                workspaceId: $workspace, request: $request)
}

mutation Save($capability: String!, $version: String!, $revision: String!,
              $workspace: String!, $request: JSON!) {
  commitPluginInstance(capabilityId: $capability, version: $version,
                       revision: $revision, workspaceId: $workspace,
                       request: $request)
}
```

| Read operation | Additional request members | Response |
| --- | --- | --- |
| `describe` | `symbol` | The current definition pin and authorized field and role metadata |
| `get` | `instance_id` | A revision with its pin, lifecycle, body and scope |
| `entity_reference` | `instance_id` | The existing ESKG `GolReference` for an active GOL entity |
| `search` | `symbol`, optional `instance_id`, `fields`, `document_id`, `related_to`, `after`, `limit` | Active revisions in ID order, with exact conjunctive equality including full arrays |
| `context` | `instance_id` | Version 1 with the root and a bounded neighborhood |
| `model_context` | `instance_id` | Independently transfer-authorized neighborhood with only roles in each body |

Use `after` with the last returned instance ID. A page is limited by the
approved `max_nodes` (1 through 64). Gateway checks field equality after
admission and scans at most 256 candidates per request. A larger unresolved
scan fails closed. Narrow it by document or direct link. A denied row or an
expired file cannot match a field predicate. A provider outage fails the
request. The context includes direct entity references and incoming declared
relations with all participants that fit together. An inaccessible participant
aborts traversal. Every returned node is checked again for revision and
authorization before disclosure. No client snapshot conveys access.

A mutation takes `request_id`, `instance_id`, `expected_revision`, `definition`,
`state` and `body`. Use a canonical UUID for each request and instance. Supply
the exact `definition` object returned by `describe`. Creation expects revision
zero and state `active`. Replacement sends the full body at the last observed
revision. Empty maps or lists may be omitted. All GOL integers are decimal
strings. Role values are arrays of instance UUIDs. Document identifiers are
32 lowercase hexadecimal characters. Assertions bind a field to a linked
document. `retired` is terminal and freezes the previous body.

The mutation accepts an additional `migrate_from` pin for a reviewed full
replacement after publication changes. The previous pin must equal the
locked head. The new pin must be current. Migrate targets before their
sources where the module version is unchanged. Reads across generations
fail closed. Incoming links prevent migration to a different module version
and prevent retirement. For linked upgrades and cycles,
[submit an atomic migration group](plugin-migrations.md) using
`migratePluginInstances`. The group shares one destination publication.

Retry an ambiguous result with the same request ID and identical input.
Gateway rechecks permissions even for an accepted replay. A stale revision
or reused ID with different input produces `INSTANCE_CONFLICT`. A malformed
request produces `INSTANCE_INVALID`. Other failures use a generic denial.
The caller must discard protected state on loss of access.

## Associating an authorized document from another application

A destination may declare `document_imports` in its business context. Each
entry fixes the source capability, version, entity symbol and allowed
destination entity. This optional declaration does not install a connector
or authorize a lookup. It is separate from sharing an ontology.

After reviewing the intended transfer, submit an ordinary create with one
document and an SDK `DocumentImport`. The selection pins the source activation
revision, definition, instance ID and positive record revision. Both sessions
use the caller's tenant and workspace. Gateway resolves the durable source
installation, checks read and transfer access and verifies the selected
document is attached. Destination admission independently checks the Library
file and proposed body. Source fields, credentials and grants stay behind.
Workers cannot select an import through a proposal.

An import rule can also name a local field in `source_digest_field`. For
example, the Attachment rule uses `sha256`. Gateway requires the source
revision to assert that exact field against the selected document. Its
lowercase hexadecimal SHA-256 must match the checksum verified by the
Library during upload. A missing assertion, missing checksum or mismatch
blocks the import, including a replay. This checks the selected source
revision. It cannot prove the original connector supplied the digest if
a source writer can replace both the digest and its assertion. Only one
rule may bind a given source capability, version, symbol and destination
entity.

PostgreSQL locks the active source head in the destination transaction
while keeping tenant, workspace and owner fixed. An immutable receipt
binds the source selection and installation to the accepted request.
Changing the source on replay conflicts, and retrying an unchanged request
still requires current access. There is no distributed transaction with
external authorization services. Revoking source access prevents a new
transfer. Already admitted references retain independent file and
destination checks.

## Ownership and evidence

[PostgreSQL](../../../schemas/postgres/README.md) stores the immutable revision
ledger, head, live indexes and publication work in a single transaction with
forced row-level security. A writer rechecks the previous locked revision,
the replacement, participants, file permissions and current activation.
The archive worker [publishes a derivative](gol_remote.md) through conditional
writes and verified immutable pins. The [GOLC snapshot codec](gol_archive.md)
accepts a trusted consistent read. A snapshot never becomes a second active
pointer. Storage and credentials stay inside trusted adapters.

An [ESKG reference](eskg.md) describes the compiled symbol. It cannot
materialize a business relation as a structural edge or establish that a
particular observation is authoritative. The [HippoRAG projection](library_retrieval.md)
uses temporary aliases, strips fields and files and rechecks the authorized
neighborhood before returning ranked references. MCP and Pengolo also
recheck the binding for the temporary generation. See the
[tool contract](../../../services/mcp/README.md).

The [Verus harness](https://github.com/Aeluin-Technologies/GOL/blob/924829f5bc0c554be6751de0d3348c666c0bbaeb/rust/proofs/ifc.rs) checks
that combining two independent relationship, contextual and flow decisions
allows a release only when both inputs satisfy the sink. This is a scalar
property of the shared executable kernel. It says nothing about network
freshness, database isolation, generated policy correctness or a race after
the last check. Runtime tests cover those boundaries separately.

## Reproducing qualification

Use the Linux BuildBuddy runner with the repository's `ci`, `release` and
`ci-test` configurations. The integration targets require isolated Docker
daemons. The [Prism operator](../../../tests/e2e/test_plugin_instances.py)
creates its own ephemeral catalog, grants and keys. No production database
or installation is required.

| Target | Evidence to inspect |
| --- | --- |
| `//tests/e2e/fixtures/prism:prism_test` and `//plugins/tests:instance_sdk_test` | Package discovery, proposal validation, exact approval, bounded transport and response binding |
| Upstream GOL Cargo tests with all features and Docker | Instance validation, identity pins, GOLC corruption and remote reads |
| `//services/gateway:gateway_test` | Live authorization, database isolation, contention, outbox recovery, authenticated encryption and erasure |
| `//tests/e2e:plugin_instances_test` | Activation, GOL publication, worker proposal, writes and replay, linked Library file, vault, denied traversal and reinstallation |
| `//machine-learning/scribe/tests:instance_retrieval_test`, `:plugin_context_tool_test` and `//services/mcp/tests:workspace_test` | Authorized projection and revocation across graph and tool boundaries |
| `//front/dashboard:extension_ui_test` | Schema-driven editing, reference validation and rejection of inconsistent responses |

Prism exercises the packaged proposal worker in the test host. The fixture
constructs the Vision output envelope and checks the independent approval.
It does not deploy an OCI image or demonstrate scheduling on a Vision cluster.

The [database migration regression](https://app.buildbuddy.io/invocation/1af20024-765b-4296-b4d2-0479133c4c7a)
passed after making the table, index and policy setup repeatable.
The [Gateway and receipt run](https://app.buildbuddy.io/invocation/50ed9276-e21c-4fca-aeb9-0625d46b8ebe)
passed with the default stack size.

The [extended Prism run](https://app.buildbuddy.io/invocation/c54bf739-d22a-4baf-b9ab-8c7c525ee1d7)
passed all three targets. The operator observed four distinct verified pins
and no pending work for the three objects. The entity supplied the expected
compiled provenance and the relationship was refused as an ESKG entity.

The [engineering checks](https://app.buildbuddy.io/invocation/3040a875-a711-49d4-9b61-929b576bf435)
passed architecture, Python CI, Rust, negative controls and Rustdoc.
The [coverage run](https://app.buildbuddy.io/invocation/b0bbfd0f-4016-4131-8ba8-954e5837b5b6)
passed all 399 targets and collected the CRAP report in CI warning mode.
The [Python report](https://app.buildbuddy.io/invocation/65c67e25-a3f8-4a11-be24-f268c84c439f)
had no diagnostics in the changed Python files. There were 125 diagnostics
elsewhere in the repository. See [embedding qualification](embedding-profiles.md#qualification)
for the separate profile, database and inference checks.

The BuildBuddy presubmit ran in groups. The [main group](https://app.buildbuddy.io/invocation/a22ceffa-1cc9-41cf-9702-37034a294776)
passed all 405 targets. Runs for targets tagged `exclusive-if-local` covered
[Vision coverage](https://app.buildbuddy.io/invocation/b745bf9d-103f-4a82-8902-9fe432848175),
[authentication, proxy and storage](https://app.buildbuddy.io/invocation/da878246-600a-4188-b17c-d1272cc51b66),
[pipeline grants and publication](https://app.buildbuddy.io/invocation/643157b5-c8eb-44db-93c1-ed514bfd817a),
[pipeline lifecycle](https://app.buildbuddy.io/invocation/0851a43f-fe4b-47c5-b807-24f56a07063a),
[dashboard, Pengolo and GOL](https://app.buildbuddy.io/invocation/0dc6562c-bff1-4967-a813-333c7fe84f21)
and [Prism and embedding retrieval](https://app.buildbuddy.io/invocation/f24fd327-592c-4aca-a8b6-a403f2a5c7ff).
These runs cover successive working revisions. They do not include manual
benchmarks, periodic jobs or image layout checks.
