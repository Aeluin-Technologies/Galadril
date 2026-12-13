# Installation identity and recovery

Registry maintains one activation per tenant, capability and approved version.
The [activation record](../../../platform/registry/src/domain/activation.rs)
carries two distinct coordinates.

| Coordinate | Purpose | Changes when |
| --- | --- | --- |
| `revision` | Live release and compare-and-set precondition for an exact release | Revocation, activation, configuration change, dependency repair or version replacement |
| `installationId`, `installationVersion` | Durable namespace and original version for GOL and vault data | A new installation starts |

The first activation assigns its UUID and version as the durable coordinates.
Gateway obtains them from Registry over the authenticated release channel.
A caller can present the activation revision but cannot choose a namespace.
Each instance request still checks the current release, tenant, workspace,
object grants, document permissions and exact GOL definition. A stale
activation cannot authorize a read or a write. Neither coordinate confers
access on its own.

## Lifecycle

Use the [catalog mutation](galadril_plugin_api.md#installation-lifecycle-and-resource-configuration)
as an authorized tenant manager. Read the current catalog again after a
conflict, a timeout or a lost response.

- **Configure** an active release using its exact revision. An unchanged
  request preserves the revision. Configuration changes retain the data ID.
- **Deactivate** with `state: REVOKED` and the current
  `expectedActivationRevision`. This retains data and rotates the revision.
- **Resume** with `state: ACTIVE`, `resumeInstallation: true` and the
  revision of the disabled release. Review its dependencies and supply the
  required consent digest and parameters. Registry rejects stale revisions,
  missing retained identities and simultaneous version replacements.
- **Install fresh** by activating an explicitly revoked release without
  recovery. This creates a separate namespace and removes the old association
  from the current catalog. The old records remain subject to retention.
  Standard reactivation cannot later restore a superseded association.
- **Replace** a version using its `replacesVersion` and `replacesRevision`
  and the target's own preconditions. Registry transfers the durable identity
  and retires the source in one tenant commit. The source cannot resume the
  transferred identity. A target with a separate retained installation
  rejects replacement. The business ontology ID and existing vault slot
  kinds and retention periods must remain unchanged. Slots may narrow their
  purposes. New slots are allowed.

A release disabled by a stale dependency still owns its namespace. Reviewing
and refreshing the dependency pins preserves that identity. Registry never
reuses an old activation epoch for published executable effects.

## Migration and operation

Upgrade Registry before Gateway, then upgrade clients. Quiesce activation
changes during mixed-version deployment. Old Registry binaries cannot read
the new identity field and reject the dedicated gRPC `RESUME` transition.
Before rollout, preserve a restorable tenant snapshot and verify the current
active release coordinates. Legacy active records derive the original identity
from the existing revision and version on read. The next transition persists it.
This requires no GOL row rewrite, grant replacement or vault re-encryption.
Compare `installationId` and `installationVersion` with the recorded values
after rollout and after a test reconfiguration. A legacy revocation that
already lost its original UUID cannot be inferred safely. Recovery of such
data requires separate reconciliation against trusted historical snapshots.

Use `InstanceSettings.installation_id` for the durable ID and
`InstanceSettings.activation_revision` for the live revision. Omitting the
latter works for a first activation only. For active [vault](plugin-vault.md)
operations the HTTP field named `installation_id` retains its original wire
meaning of activation revision. Gateway maps it to the original version and
UUID. Keep the durable coordinates and handle available for owner erasure
after deactivation.

A Registry transition does not publish an ontology, migrate a GOL generation,
extend retention or restore revoked grants. [Instance migration](plugin-instances.md)
requires separate admission and revision preconditions. Registry, PostgreSQL
and the external authorization services do not share a transaction.

## Verification

The [Registry transition test](../../../platform/registry/tests/grpc_security.rs)
covers changes to configuration, stale replacement, upgrade, recovery,
dependency revocation and repair, and attempts to recover a transferred
namespace. [Domain tests](../../../platform/registry/tests/unit/frontend_activation.rs)
exercise legacy identity resolution and incompatible slot declarations.
The [SDK projection test](../../../plugins/tests/instance_sdk/test_projections.py)
checks that requests carry the new activation while results retain the old
data ID. The [Prism integration](../../../tests/e2e/test_plugin_instances.py)
exercises the service boundary separately. Run these with the BuildBuddy
targets documented in [plugin application data](plugin-instances.md).

## Shared package publication

The [SDK](../../../platform/plugin_sdk/README.md#shared-gol-packages) records
the package owner, plugin version and package version in each approval's
`ontology_binding`. Only the owner provides the source digest. Registry hashes
each sorted package-relative path and its UTF-8 content, framing each byte
sequence with an unsigned little-endian 64-bit length. Changing source bytes
requires a new package version and a new approved release. These approvals
do not modify older release fingerprints.

1. Approve both releases with the consumer's exact owner dependency. Activate
   the owner in the tenant.
2. Publish the owner's reviewed GOL package. Ordinary authoring can reproduce
   the publication with identical paths and bytes. Explicitly attributed
   publications must also match all three origin fields.
3. Activate the consumer. Registry checks its pinned dependency revision and
   opens the current publication at its recorded source revision. Gateway
   checks that generation on instance operations and checks the live release
   again before returning data. A different draft leaves the active publication
   intact. Publishing a changed package blocks access through the old approval.
4. Upgrade the owner and consumer approvals together. Publish the approved
   package, then update the consumer's dependency and review its activation.
   Migrate existing records explicitly. Only migration may read the former
   generation as a source under the migration policy.

While the publication is missing or incompatible, Marketplace shows a disabled
entry and Registry withholds the executable and frontend. Publishing the
approved bytes restores access for an otherwise active installation without
rotating its revision. Revocation and recovery preserve the installation rules
above. The package dependency grants no access to the owner's records, vault or
workspace.
