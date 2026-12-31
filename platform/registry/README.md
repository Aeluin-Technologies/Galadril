# Model profiles in Registry

The Gateway-only RPCs `GetModelProfile`, `PutModelProfile` and `ResolveModel`
manage versioned configurations and resolve logical operations. Use a tenant
identity with `platform=false` or the empty identity with `platform=true`.
Platform scope lives outside tenant discovery and cannot be selected by a
tenant name. The Gateway authenticates and authorizes the actor independently.

Tenant writes require the exact head returned by the read. The first
platform write omits `expected_revision`. Subsequent platform writes require
the current platform revision. Profile writes use the same lakeFS branch
compare-and-swap and historical snapshots as pipelines. Unrelated tenant
edits advance the write fence while preserving the original model commit
in subsequent receipts. The owner supplies a
closed set of definitions, deployments, connections and bindings. Connections
accept only opaque credential references. No executable class, source URL or
runtime package can be selected by a pipeline slot.

An inference step declares a `model_requirement` with a `slot` and a
`capability`, `ontology_required: true`, and the authorized transfer symbol
in `params.gol_transfer_symbol_key`. Resolution chooses an exact tenant
binding first, then a tenant default, then a platform default. An unavailable
deployment or failed lookup terminates resolution. A plugin manifest may
enumerate up to 32 distinct slots in `model_requirements`. This declaration
confers no permissions.

The reserved `document.privacy` slot accepts only an explicit operator
binding for `scientific`. It never uses a tenant or platform default.
An operator may stage an unbound private deployment for a rotation.
Removing the binding disables new resolutions without removing the
snapshot needed for historical checks. Streaming is disabled. The
target declares `kind: private`, `runtime: gliner` and an `artifact`, without
CPU or GPU settings. The definition accepts only `text`, with input schema
`private-sources` and output schema `pseudonymized-text`. The receipt names
the `private` provider and `gliner` adapter. The isolated preprocessor
mounts `$GALADRIL_MODEL_ARTIFACT_ROOT/platform/<weights>/` read-only.
Neither a Ray target nor a remote provider can receive the original sources.

`ResolveModel` returns `NOT_FOUND` only when no binding applies to a
valid request. An unavailable deployment, an unknown tenant or a storage
failure cannot be interpreted as permission to use another model.

The internal plan carries the applicable deployment metadata. Record only
its `execution` as provenance. The restricted target may carry a Vault handle.
Reopening an immutable revision checks historical configuration. A live
execution requires fresh authorization and credential checks.

### Embedding qualification

An embedding binding supplies `deployment` (index), `query_deployment`
and `embedding_profile`. Both roles are resolved from one revision. A
version 1 pair has local artifact identities. A version 2 pair contains
at least one remote encoder. Its `remote_identity_sha256` hashes the
compact sorted JSON object containing `provider`, `protocol`, `endpoint`,
`model` and `revision`. This identifies the declaration only. Provider
weights may change independently. Key rotation and reranking are outside
the vector-space fingerprint. Changing either encoder contract requires
a new space and a reindex before its historical data can be searched.

### Importing a local snapshot

Provision a dedicated bucket through `connectors.s3.models_bucket` (default
`models`). Mount the same persistent volume at
`GALADRIL_MODEL_ARTIFACT_ROOT=/var/lib/galadril/model-snapshots` in Registry
and Vision. Registry requires exclusive write access. Vision reads it
without write permission. Keep the volume unavailable to tenant workloads.
Grant each uploader write access only to its own staging prefix. Registry
needs read access to authorized staging prefixes and list/delete access
for the tenant staging area during erasure. Only the authenticated Gateway
can invoke `DeleteTenant`, with the exact tenant repeated for confirmation.
The operation purges the installed tenant directory and dedicated staging
prefix before deleting its Registry repository. Operator snapshots remain
separate. Versioned object buckets require independent lifecycle controls
for noncurrent versions.

1. For a tenant, use scope `tenants/<tenant_id>`. The operator uses
   `platform`. Select a supported runtime and its exact file set.
2. Build a compact UTF-8 JSON object mapping relative filenames to lowercase
   SHA-256 digests of their bytes. Sort keys lexicographically and omit any
   final newline. The SHA-256 of these canonical bytes is `artifact.weights`.
3. Upload files under `staging/<scope>/<weights>/` preserving names.
   Upload the canonical object as `manifest.json` in that prefix last.
4. Save the profile with its target, runtime and, for Ray, CPU and GPU
   requests. Supply an `artifact` carrying `version`, `license`, `weights`,
   `tokenizer`, and `preprocessing`. Registry streams the exact objects and
   checks every digest. A completed directory is renamed atomically to
   `<scope>/<weights>` before publishing the profile. Reuse rechecks the
   installed bytes without re-reading mutable staging objects.

| Runtime | Required files | Tokenizer digest | Preprocessing digest |
| --- | --- | --- | --- |
| gliner (private operator only) | `gliner_config.json`, `model.safetensors`, `config.json`, `tokenizer_config.json`, `spm.model` | `spm.model` bytes | UTF-8 runtime name |
| llama-gguf | `model.gguf` | GGUF bytes | UTF-8 runtime name |
| qwen3 | `Qwen3-Embedding-0.6B-Q8_0.gguf` | GGUF bytes | UTF-8 runtime name |
| qwen-reranker | `qwen3-reranker-0.6b-q8_0.gguf` | GGUF bytes | UTF-8 runtime name |
| bge | `tokenizer.json`, `onnx/model_quantized.onnx` | Tokenizer bytes | UTF-8 runtime name |
| qwen3-vl (operator only) | Safetensors, tokenizer, config and processor files in the [allowlist](src/adapters/model_artifacts/manifest.rs) | Tokenizer bytes | `processor_config.json` or `preprocessor_config.json` bytes |

For `llama-gguf`, select a ChatML-compatible text generation checkpoint.
The host supplies the fixed template. The canonical manifest contains only
`model.gguf`. Declare `capabilities=["generation"]`, `modalities=["text"]`,
`max_batch=1`, `streaming=false`, a context from 512 to 8192 and `gpus=0`.
Registry verifies the snapshot and declared constraints. The native runtime
checks the actual checkpoint when loading it.

Registry admits one import at a time per process, up to 128 MiB/s,
16 GiB and 256 files per snapshot, and 64 GiB per owner. The Gateway's
dedicated write client allows 15 minutes. Other Registry calls retain
their ordinary timeout. A failed profile write may leave an unreferenced
content-addressed snapshot. Retain historical snapshots required for
replay and manage storage reclamation separately.

## Legacy tenant embedding approvals

When neither a tenant nor a platform model profile exists, operators can mount a read-only
operator file at `/etc/galadril/embedding-profiles.json` in Registry and set
`GALADRIL_EMBEDDING_PROFILES_FILE` to that path. The file is read on startup.
Invalid configuration stops startup. With this file alone, an unlisted tenant or
a deleted tenant receives no approved spaces. The Gateway credential is required
for the `ListEmbeddingProfiles` RPC. Gateway still checks caller permissions.
Any model profile, including an empty one or a generation-only profile,
disables the operator catalog for the affected tenants. The legacy client
requires a positive `operator_catalog` marker on the returned profiles.

The following valid manifest grants no access. Replace each empty array with
the complete profiles approved for that tenant. The file supports up to 1 MiB,
1,024 distinct tenant IDs and 16 distinct spaces per tenant.

```json
{"version":1,"tenants":[{"tenant_id":"example","profiles":[]}]}
```

## Issuing a profile

1. Independently verify the exact model revision and immutable execution
   assets, including preprocessing and tokenizer assets. Capture the effective
   parameters and instructions from the trusted execution adapter. Review both
   directions even when they use the same checkpoint.
2. Use the [pipeline contract](../pipeline/src/galadril_pipeline/embedding_profiles.py)
   to derive each encoder with `Encoder.observe` and the complete space with
   `EmbeddingProfile.create`. Export with `model_dump(mode="json")`. The
   [cross-language fixture](../pipeline/tests/fixtures/embedding_profile.json)
   illustrates the wire format with synthetic identities reserved for tests.
3. Approve a pair only when its query and index encoders were trained or
   qualified for the same space, including the selected metric and modalities.
   Keep the manifest outside plugin write access. A valid hash proves content
   identity and cannot grant approval on its own.

Version 1 uses lowercase SHA-256 over compact UTF-8 JSON with recursively
sorted keys, literal Unicode and no floating-point numbers. Each execution
digest omits its own `execution_id`. The space digest omits `space_id` and
includes both complete encoders with their execution digests. Normalization
is L2. Supported metrics are `cosine` and `l2`.

## Rotation and revocation

For a planned migration, provision the new execution assets, add their space
alongside the previous one, restart Registry replicas with the same manifest,
then reindex and check coverage before retiring the old space. For emergency
revocation, remove the space and drain replicas holding the old approval.
Remove tenant approvals before reusing a deleted tenant ID. A change to a
revision, artifact, instruction, parameter, dimension or metric changes the
space. Never relabel historical vectors or reuse a cache for a different space.

## Published ingestion destinations

A pipeline declares its upload policy on a source. The root deployment pins
the policy, parser, content types, group and key matcher. Source field
`ingestion_block` selects a direct consumer and `ingestion` declares its
destination, qualified GOL symbol, formats, byte limit, required metadata,
effects and logical model requirements. Only the selected consumer handles
an upload, even when other steps reference the same source. Its
`params.gol_transfer_symbol_key` must equal the declared `symbol_key`.
The consumer supplies the capability
identifier and version. Plugin manifests may reference a source through
`ingestion_requirements` but acquire no authority by doing so.

A secondary resource uses `secondary_ingestion` with its own `match_pattern`
and `contract`. It must have a distinct destination in the same ontology,
only the `attach` effect and no model requirements. Secondary files may have
opaque names. Content inspection and authorization remain mandatory. Intake
must never start a second pipeline for such a file.

Legacy sources with exactly one direct consumer can project known formats
from a parser and content types. A source with multiple direct consumers
requires an explicit ingestion declaration to appear in upload discovery.
They still need an active GOL binding, a unique live publication and an
authorized destination. Never interpret an empty group or symbol as a grant.

The reserved operator package `galadril.ingestion` supplies document
destinations outside a pipeline. Install the exact bytes of
`infrastructure/gol/ingestion.gol` as `ingestion.gol` for each tenant through
the ordinary save, validate and publish workflow. Its first line binds the
SHA-256 of the companion `ingestion.json` projection. Update both files as
one reviewed release, rebuild the Registry and Gateway, then publish the
new package. A modified, plugin-owned or outdated publication is unavailable
for document admissions. Re-resolve the live GOL authority before each effect.

## Acquisition source publications

Only an authenticated Gateway may call `GetSources` and `ChangeSource`.
Gateway checks the actor, operator profiles and live grants. Registry stores
opaque connection and selection handles in the tenant pipeline artifact.
Every command compares the tenant head returned by the last read and creates
one immutable lakeFS commit. A stale writer must reload the snapshot before
making another decision. The independent generation counter advances on
every successful transition and fences old workers across unrelated commits.

| Command | Accepted previous states | Result |
| --- | --- | --- |
| Create | Unused identity | Draft |
| Update | Draft, validated, suspended | Draft |
| Validate | Draft | Validated |
| Activate | Validated, suspended | Active |
| Suspend | Active | Suspended |
| Revoke | Draft, validated, active, suspended | Revoked |
| Delete | Revoked | Deleted tombstone |

Creation and update take the author as owner. Other transitions preserve
ownership. At most 32 live sources and 512 lifetime identities, including
tombstones, fit in a tenant snapshot. Retiring a source frees a live slot.
Deletion preserves the identity fence and historical commits. Tenant erasure
remains a separate operation.

Validation and activation both require an exact deployed pipeline revision,
one primary ingestion route and an active GOL generation with matching
provenance and symbol. A representative upload key checks the group,
filename and MIME declaration against the published matcher. Every actual
upload still requires independent inspection, exact key matching and a
live authorization decision. A committed desired state grants no permit.

### Scientific executable approvals

The optional `scientific_binding` belongs to the operator's executable
catalog. Every action of the same GOLM package must carry the same complete
reviewed recipe or all must omit it. The catalog limit remains 256 KiB.
The [integration fixture](tests/gol_linkage.rs) constructs a two-plugin
approval. The [domain tests](src/domain/gol/linkage/tests.rs) independently
specify the expected transfer obligations.

| Field | Required value |
| --- | --- |
| `recipe` | UTF-8 JSON string accepted by the GOL scientific compiler |
| `sha256` | Compiler fingerprint covering normalized recipe and checked plan |
| `action` | Exact scientific and executable GOLM action key |
| `implementation` | Reviewed scientific solver or action key implemented by this capability |
| `anchor` | Exact published transfer symbol, including ontology and `::` |
| `obligations` | Complete compiler-derived set the operator reviewed against this live transfer gate |

A private scientific approval also requires the identical SDK transfer
anchor on its validated archive receipt. A receipt predating this annotation
cannot establish that match. Discovery annotations alone confer no scientific
approval. The executable profile supports at most one data input and exactly
one output per scientific action, excluding synthetic grant inputs.

An operator may use this profile only where the same transfer gate enforces
every listed obligation. Separate per-symbol authorities and joins require
a different execution profile. Use projection v2 and pin the artifact of
each contributing plugin. A solver name in the approved recipe is covered
by that artifact pin. Registry cannot establish that arbitrary implementation
code computes the approved equation. Independently qualify that correspondence
and retain protected recipes, certificates, artifacts, catalog releases and
compiler versions for replay. A tenant snapshot stores release commitments.
It cannot reconstruct missing operator evidence.

Registry compiles each immutable approval on catalog load. Before activation
and dispatch it checks the complete linked executable graph against that
compilation, including dormant successors. Interacting owners must share a
single reviewed configuration. An owner cannot be split across simultaneous
packages. The operational order must preserve each scientific edge, including
actual result delivery and transitive controls. Foreign dependencies require
an ancestor installation epoch. A change to an approved recipe requires
new release versions and review.

Revocation and replacement retire active scientific descendants in the same
tenant commit. Restoring a predecessor cannot revive a previous dependent
epoch or published pipeline. Explicitly requalify and reactivate dependents,
then publish a fresh pipeline under current authority. No proposal updates
the operator catalog automatically. Revocation remains independent of remote
publication availability. Current live checks still apply to historical
revisions.
