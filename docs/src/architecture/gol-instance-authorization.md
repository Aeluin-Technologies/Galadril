# GOL instance authorization

Gateway binds each record to the authenticated tenant and owner, the current
installation revision, a private workspace UUID, the record UUID and an exact
published GOL symbol. A plugin cannot supply a principal, a SpiceDB object,
an IFC label or a storage destination. Registry publication provides schema
metadata. It does not create business instance grants.

## Deployment and creation

The existing [SpiceDB contract](../../../schemas/spicedb/schema.zed) requires a
source and current object authority for writes. An administrator must provision
each concrete `gol_resource` before the first write. This includes relations.
Installing a plugin, selecting a workspace or attaching a Library document
cannot provision those grants. A deployment without a qualifying source
cannot create records under this policy.

1. Publish the GOL package with its read, write, describe and transfer
   contracts. Activate the approved release. Give the user tenant membership,
   the required ontology access, GOL IAM clearance and metadata access to the
   declaration, all fields and each referenced definition. Registry creates
   the publisher's `__schema` tuples at publication.
2. Select the workspace and reserve a new lowercase hyphenated UUID for each
   instance. Use the actual activation revision as the installation ID. The
   administrator and the caller must use exactly the same identifiers.
3. Derive the logical data ID in trusted provisioning code. Serialize the
   ordered array `[owner_id, installation_id, workspace_id, instance_id]` as
   compact UTF-8 JSON with the escaping of Rust `serde_json::to_vec`. Prefix
   the lowercase hexadecimal SHA-256 digest of those bytes with `instance:`.
   Use the [canonical GOL bridge](../../../infrastructure/gol/bridge.json)
   to encode the authenticated tenant, ontology module, local symbol and this
   logical ID. The four UTF-8 components are hex-encoded separately in
   lowercase and joined by hyphens. The implementation is
   [resource](../../../services/gateway/src/application/usecases/gol/instances/policy.rs)
   followed by `authorization::Instance::object_id`.
4. Bind the concrete resource's `scope` to the tenant, `ontology` to the
   tenant-qualified ontology, and `source` to a trusted raw source the owner
   can view. Use the deployment IAM encoding for user and source identities.
   Grant `writers` to the actor for ordinary create, read and replacement.
   The current policy requires ontology edit for writes. An independent
   `readers` or `owner` grant can also allow transfer. Keep the grant set
   minimal. Never copy schema metadata tuples onto data objects.
5. Supply the reserved UUID to Studio or the SDK with the exact definition pin
   returned by the describe query. A different owner, workspace, installation,
   module or local symbol selects another object. Re-activation changes the
   installation revision and requires provisioning that distinct namespace.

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
