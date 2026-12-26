# Galadril gateway 🌉

> *"A stranger could not match his will against the stone, nor make it obey him,
> unless he possessed the rightful authority."*

The gateway is Galadril's main API. It allows staff to access, edit, and delete
data and permissions, upload documents, and track their progress using GraphQL.

The API therefore uses multi-layered authentication:
1. Envoy validates JWT signatures, issuer, audience, and expiration over TLS;
2. Checking specific permissions on SpiceDB (ReBAC);
3. Verifying request context with Cedar (ABAC).

Only after these three permission checks, requested data is extracted via
PostgreSQL using RLS. Every access, update, or deletion is permanently recorded.
Changes to the ontology and pipelines are tracked in detail, supporting Git-like
operations such as branching, merging, and version history.

The binary listens only on loopback beside Envoy and consumes verified claim
headers for both HTTP and WebSocket upgrades. It holds no JWT signing keys.
Internal Registry and Scribe calls use local egress listeners with workload mTLS.
See [proxy operation](../../docs/src/operations/proxies.md) for provisioning,
rotation, readiness, and the remaining connector transport requirements.

The library uses `pengoloLibraryChanges(projectId)` on the existing authenticated
GraphQL WebSocket. A PostgreSQL trigger emits scope-only invalidations after
committed file changes, including indexing progress and publications from other
Gateway replicas. Each Database owns one additional LISTEN connection, separate
from the transaction pool. Disconnects and lagged receivers cause a fresh
snapshot; notifications are hints, not durable file data.

Gateway filters tenant and personal/project scope, rechecks live permissions
before each invalidation, and rechecks quiet subscriptions every 30 seconds.
The browser coalesces notifications, reloads its displayed cursor pages through
the normal authorized API, and releases the subscription when the view is
hidden or deactivated. There is no periodic library request in the browser.

## Typed GOL worker admission

Roll out Registry first, Gateway second and Vision last. Drain old Registry
replicas before enabling typed publications. Keep those publications disabled
during rollback to an older authority. An old Registry paired with an old
Gateway cannot enforce the v2 protocol.

- Registry checks the live root and the selected block. Only authenticated
  `GetGolBinding` returns an explicit `projection_version`. Version 1 has no
  projection publication digest. Version 2 requires exactly one
  `x-galadril-projection-version: 2` metadata value. Older Gateway clients
  cannot obtain a v2 binding by ignoring unknown protobuf fields.
- Vision sends `projectionPublicationSha256` for typed blocks during open,
  checkpoint lookup and restore. This lowercase hexadecimal SHA-256 covers
  the exact `GetRuntimePipeline.definition_json` bytes of the entire root.
  It is distinct from the artifact hash and the per-step type contract.
  Legacy worker requests omit the field.
- Gateway compares the expectation with Registry's
  `projection_publication_sha256` before granting or reusing a lease and
  before admitting a lookup or restore. It retains the expectation across
  reader refreshes, checks it when sealing typed results and rechecks every
  effect permit. Missing versions, malformed digests and mixed or downgraded
  responses deny admission, including v1 requests against an old Registry.
  Legacy blocks incur no additional RPC or publication hashing.

A matching digest grants no permission. Tenant, source, lineage, generation,
capability activation, relationship and information-flow checks still apply.
The binding relies on authenticated Registry and Vision hosts. Changing the
serialization requires a coordinated publication refresh.

### Stage checkpoints

Gateway signs the admitted lease's historical publication SHA-256 inside each
typed stage checkpoint (format 2, HMAC domain `galadril.gol.stage-checkpoint.v2`).
The signed payload is identical in meaning for inline and detached evidence.
Restoration requires the stored digest, Vision's expectation and the live
Registry response to agree even when the revision identifier has not changed.
The sealed admission retains that digest until the transfer is authorized.
A restored checkpoint never authorizes fresh computation.

Version 1 keeps its original encoding and key domain. It is accepted only for
a live v1 binding. There is no fallback between formats. Any experimental
typed result sealed before format 2 lacks this evidence and must be recomputed
under a fresh admission. Do not relabel or re-sign it as a v2 result.
