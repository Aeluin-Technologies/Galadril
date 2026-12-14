# GOL instance authorization

Gateway binds each record to the authenticated tenant, a personal or project
namespace, the [durable installation](plugin-installation.md), the workspace
UUID, the record UUID and an exact published GOL symbol. A plugin cannot
supply a principal, a SpiceDB object, an IFC label or a storage destination.
Registry publication provides schema metadata. It grants no instance rights.

## Preparing authoring access

Publish the GOL package and activate its approved release. Give the user
tenant membership, appropriate ontology access, GOL IAM clearance and
metadata access to the declaration, all fields and each referenced
definition. Registry creates the publisher's `__schema` tuples at publication.

Use the initial activation UUID as the installation ID. Reconfiguration,
explicit recovery and approved version replacement preserve this identity.
A fresh installation receives a different UUID and requires separate grants.
Each request still supplies the current activation revision.

For interactive creation, a trusted operator prepares two resources in
[SpiceDB](../../../schemas/spicedb/schema.zed). Bind both to the tenant
through their `parent` relationship.

| Resource | Required access |
| --- | --- |
| `raw:<tenant>/gol-authoring/<installation_id>` | The trusted source of manually authored data requires `view`. Use a scoped reader grant. |
| Personal authoring project `project:<tenant>/gol-<installation_id>` | Require `edit` for reservation in personal workspaces. |
| Existing Pengolo project `project:<tenant>/<32-hex-project-id>` | For a project workspace require current project visibility and `edit` instead of the personal authoring grant. |

The authoring source is an operator-controlled IAM anchor. A document
upload, a plugin manifest and a model proposal cannot select or create it.
The existing source permission remains necessary on subsequent reads and
writes.

## Reserving one identity

An authenticated Studio user may reserve a fresh entity or relation ID.

```graphql
mutation Reserve($capability: String!, $version: String!, $revision: String!,
                 $workspace: String!, $symbol: String!) {
  reservePluginInstance(capabilityId: $capability, version: $version,
                        revision: $revision, workspaceId: $workspace,
                        symbol: $symbol)
}
```

[Gateway](../../../services/gateway/src/application/usecases/instances/reservation.rs)
checks the approved release and current metadata. Its
[provisioner](../../../services/gateway/src/application/usecases/gol/instances/provision.rs)
requires tenant view, project edit, ontology edit and source view with the
authenticated context. It generates a UUID and atomically creates the
`scope`, `ontology`, `source` and `writers` relationships only if the
concrete resource has no relationships. Only the authenticated user receives
the writer tuple. There is no owner, transfer, execution, metadata or
domain-specific grant. The authority rechecks the release before returning
the ID. Plugins have no reservation or grant administration method.

Keep the UUID and use it with the current definition pin and revision zero
in the ordinary commit operation. Custom GOL permissions must be granted
separately. A reserved ID carries no payload. Reservation and commit are
separate operations. An interrupted reservation can leave unused tuples.
Reconcile orphan grants as an operator before removal. Repeating a reservation
requests a different UUID. Retry an ambiguous commit with the original ID,
request ID and command.

## Personal and project namespaces

A lowercase hyphenated UUID selects the authenticated user's namespace.
The explicit selector `project:<uuid>` selects the corresponding Pengolo
project. Gateway stores the canonical UUID in `workspace_id` and the tagged
namespace in `actor_id`. The latter remains the personal user ID on private
records. PostgreSQL records the authenticated writer separately in
`gol_instance_revisions.writer_id` and compares it during replay.
Existing personal revisions use their original owner as the writer.

Project reads require live Pengolo ownership or a visible shared role and
project view. A tombstone or role removal overrides a stale structural
grant. Writes additionally require project edit. Each resource still
requires its own GOL permissions. To collaborate, an operator grants the
appropriate users, roles or groups access to the concrete resources and
the trusted source. A project does not share the owner's vault.

A project attachment must be a live Library file of that exact project.
A non-owner also requires `document:view` on that file. Gateway checks
visibility, project restrictions and expiration independently. Temporary
files and confidential compiler exports are excluded. The transaction
locks the selected Library rows and checks the project before linking.
Project replacements recheck prior attachments to prevent blind unlinking.
An inaccessible or expired project attachment therefore blocks replacement
until operator reconciliation.

## Existing grants and additional authorization

1. Derive the logical data ID in trusted provisioning code. Serialize the
   ordered array `[owner_id, installation_id, workspace_id, instance_id]` as
   compact UTF-8 JSON with the escaping of Rust `serde_json::to_vec`. Prefix
   the lowercase hexadecimal SHA-256 digest of those bytes with `instance:`.
   Use the [canonical GOL bridge](../../../infrastructure/gol/bridge.json)
   to encode the authenticated tenant, ontology module, local symbol and this
   logical ID. The four UTF-8 components are hex-encoded separately in
   lowercase and joined by hyphens. The implementation is
   [resource](../../../services/gateway/src/application/usecases/gol/instances/policy.rs)
   followed by `authorization::Instance::object_id`.
2. Bind the concrete resource's `scope` to the tenant, `ontology` to the
   tenant-qualified ontology, and `source` to a trusted raw source the owner
   can view. Use the deployment IAM encoding for user and source identities.
   Grant `writers` to the actor for ordinary create, read and replacement.
   The current policy requires ontology edit for writes. An independent
   `readers` or `owner` grant can also allow transfer. Keep the grant set
   minimal. Never copy schema metadata tuples onto data objects.

## Decision boundaries

Each admission verifies authentication and live ontology access, opens the
current manifest, checks authority versions and starts a fresh SpiceDB
snapshot. A snapshot is reused only across checks for that admission.
The SHA-256 pin identifies the authenticated GOLC header. The remaining pins
identify the source commit, generation, ontology, module version, local name
and declaration kind. No compilation or source loading occurs in this path.

| Request | Required GOL access | Destination and purpose |
| --- | --- | --- |
| Describe | Complete metadata projection | Deployment metadata sink |
| Read | Root and every property | `browser` / `ontology_exploration` |
| Create or replace | Read, aggregate write and every mutable property write | `registry` / `persistence` |
| Model context | Read, transfer of each value and transfer of the complete schema | `llm` / `extraction` |

Cedar decisions, trusted context, current clearance and accumulated IFC
restrictions apply to each operation. Incomplete projections fail closed.
A key is created with the record and has no direct write route. Ordinary
replacements preserve it. The relation declaration controls its roles.
Metadata covers participant types and cardinalities. The application checks
each concrete participant separately under its own current grant before using
a relation. No edge confers a participant permission.

Retired GOLC generations cannot be reopened as live authority. A migration
checks the caller's previous pin against the stored head and requires access
to the same logical resource under the current generation. It validates a
full replacement under that generation. The old payload is neither disclosed
nor implicitly converted. Revoking the concrete grant denies the next check
even if a compiled GOLC page remains cached. The PostgreSQL commit guard
rechecks dependencies and authority while the row is locked. SpiceDB and
PostgreSQL do not share a distributed transaction.

## Qualification

The [Registry regression test](../../../platform/registry/tests/plugins.rs)
compiles a key-bearing entity and checks that read and transfer have routes
while direct key writes remain unavailable. The [Gateway live fixture](../../../services/gateway/tests/support/gol_effects/revocation.rs)
publishes the neutral Prism package with RustFS and exercises SpiceDB grants,
model denial and approval, independent relation checks, wrong workspaces,
pin substitution and revocation. Run `//platform/registry:plugins_test` and
`//services/gateway:gateway_test` with the repository toolchain. The latter
requires Docker. These checks cover separate authorization decisions. They
do not establish atomicity across external authorities.
