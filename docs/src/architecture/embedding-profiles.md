# Embedding profiles

## Authority and identity

[Registry](../../../platform/registry/README.md) resolves the ordered set of
active contracts for an authenticated tenant. The default set is empty. A
plugin may select a published space. It cannot register a model by supplying
metadata or vector coordinates. Preserve each version of the operator manifest
with the signed deployment inputs, including after withdrawing an approval.
The digest stored with a feature identifies its contract even after withdrawal.
An archived contract cannot authorize inference.

The [Rust contract](../../../platform/registry/src/domain/embedding/profile.rs)
and [Python contract](../../../platform/pipeline/src/galadril_pipeline/embedding_profiles.py)
use the same [wire fixture](../../../platform/pipeline/tests/fixtures/embedding_profile.json).
Version 1 distinguishes four identities.

| Identifier | Meaning |
| --- | --- |
| Model and revision | Logical model at an exact revision |
| Artifact SHA-256 | Executable assets including weights, tokenizer and preprocessing files |
| Execution ID | Hash of the encoder contract including those assets, supported modalities, preprocessing, tokenizer, pooling, normalization, effective parameters and instruction |
| Space ID | Hash of the format version, dimension, metric and **ordered** query and index contracts |

The two roles may have different executions. Pairing is an explicit operator
decision. Equal dimensions, equal model names or equal artifacts alone convey
no compatibility. A change to either execution produces a new space even if
the other execution remains identical. Pinning protects identity. Qualifying
the semantic quality of a pair remains a separate evaluation.

[Scribe](../../../machine-learning/scribe/README.md#shared-entity-embedding-profile)
measures the loaded assets and effective runtime settings. The private
inference request specifies the approved execution for one role. The response
identifies the observed execution and carries its complete encoder contract.
The caller checks both, cardinality, dimension and finite unit length. The
workload proxy authenticates the peer. An effect ID correlates completion
inside a bounded transfer. These checks rely on the trusted worker and
inference service. They provide no hardware attestation.

## Storage and retrieval invariants

| Invariant | Enforcement |
| --- | --- |
| Idempotence | ESKG keys each observation by tenant, entity, event and event time. The profiled vector ID binds the event, entity, GOL target and space. A conflicting replay fails even if the timestamp changes. An identical replay preserves the original receipt. The document worker fences writes by source checksum, work revision and lease. |
| Coexistence | Separate vector IDs share a single ESKG observation. Document features add the space ID to the passage or fact key. GOL graph projections can use two spaces in one request. |
| Compatibility | Select a single approved space before distance evaluation. A multi-space graph combines positions via reciprocal rank fusion. Legacy vectors without verifiable lineage remain outside these comparisons. |
| Provenance | ESKG signs the vector proposal with its model revision, artifact digest, index execution and space. A document feature pins the space and index execution alongside the revision of its source unit. The complete contract resolves the artifact and other encoder. |
| Security | Enforce the authenticated tenant, live release and source permissions, effect checks and database RLS. Recheck approval before releasing results. Never turn similarity, an old receipt or a cursor into a grant. |

[Vision](../../../platform/vision/README.md#registry-approved-entity-embeddings)
indexes admitted inline text via the private Vision-only POST
`/pipeline/embed`. The published inference block declares a space and GOL
transfer selector. A sink must trace its single input back to that inference
through trusted resolution steps. Gateway checks the current tenant catalog
at transfer and persistence. Business relations are never inferred from
vector similarity.

The profiled branch derives an entity from the admitted source and record.
It never uses an index vector as a query for probabilistic identity matching.
The separate native identity resolver must present signed evidence from the
same pipeline, revision and producing block. Historical prototypes without
that binding must be regenerated. A native prototype is never eligible for
Registry-backed semantic retrieval.

`searchEmbeddings(queryText:, embeddingProfile:, modality:, k:)` uses the
first eligible approved space with indexed observations when the selector
is absent. The optional selector accepts a lowercase 64-digit space hash.
Results carry `embeddingProfile` and a distance, with smaller values closer.
Entity vectors currently have 1,024 components. Gateway checks both the
entity and originating event before disclosure. Global search can still
return exact matches if inference is unavailable. Continuations for vector
results pin the space. [Document retrieval](library_retrieval.md) exposes
cosine similarity, with larger values closer.

[GOL instance retrieval](library_retrieval.md#explicit-multi-space-ranking)
builds request-local embeddings from authorized graph labels. The same
instance can participate in two spaces without persisting private context.
Changing a projection or withdrawing a grant discards the result. Shared
Scribe processes keep no cross-request cache of these vectors.

## Migration and rotation

Apply the [entity migration](../../../platform/vision/src/galadril_vision/connectors/postgres/sql/008_embedding_profile.sql),
[document migration](../../../schemas/postgres/gateway_migrations/202612120004_document_embedding_spaces.sql)
and [evidence migration](../../../schemas/postgres/gateway_migrations/202612120005_pipeline_evidence_projection.sql)
before starting the new services. The evidence sink persists authorized text
and facts. It clears the old vector and profile together on replacement.
Gateway reads neither column. HippoRAG encodes the admitted view on demand
under its current profile. No migration assigns provenance to old data.

Dimension-wide ANN graphs compare incompatible vectors during
construction or traversal. The migrations remove them and keep the typed
pgvector columns, scoped B-tree filters and exact ranking. Plan for database
locks during migration and measure search latency against the tenant's
largest space before rollout.

Provision both executions, approve the new contract alongside the old one,
then replay the authorized Vision projection and request `indexDocument` for
authorized sources. Verify counts per space and exercise pinned queries
before changing the primary selection. Remove the old approval and drain
replicas with stale manifests. Revocation is effective once the live
authority observes it. No distributed transaction spans Registry, the
policy engines, model execution and PostgreSQL.

## Qualification

The [Vision regression run](https://app.buildbuddy.io/invocation/45ecb078-c03e-47c7-8f44-bf226ccb9be6)
passed all five targets. The [PostgreSQL and AGE scenario](../../../platform/vision/tests/postgres/profiled_branch.py)
executes the worker branch with isolated Gateway and Scribe transports.
It verifies an unchanged receipt on replay, rejects changes to the state and
vector, and retains one observation and one grant for two indexed spaces.
It then inserts rows with conflicting revision and event metadata and
checks the exact result set across both tenants. The
[negative run](https://app.buildbuddy.io/invocation/7325cadb-ee42-46cb-a24c-46d2fb4cf26e)
failed both the SQL contract and the database scenario before the read
predicate was tightened.

The [shared profile tests](../../../platform/pipeline/tests/test_embedding_profiles.py)
reject stale digests, invalid dimensions and inconsistent role widths.
[Scribe tests](../../../machine-learning/scribe/tests/test_profiled_embeddings.py)
exercise asymmetric roles, text and image inputs, stale executions, response
shape and request-local cache isolation. These tests use fixtures. They
do not measure the relevance, latency or memory footprint of production weights.

The [service run](https://app.buildbuddy.io/invocation/f24fd327-592c-4aca-a8b6-a403f2a5c7ff)
passed both Prism and [embedding spaces](../../../tests/e2e/test_embedding_spaces.py).
The latter seeds entity observations with fixture receipts, uses recorded
model outputs, shares and withdraws a real SpiceDB event grant, and uploads a
file through Gateway. It checks both document execution pins and the distance
or similarity of each selected space. This scenario does not verify signature
issuance for the seeded rows. The [evidence sink checks](https://app.buildbuddy.io/invocation/b745bf9d-103f-4a82-8902-9fe432848175)
also require projection to complete without requesting an unpinned embedding.
