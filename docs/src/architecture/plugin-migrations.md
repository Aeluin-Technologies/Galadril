# Linked instance migrations

A host can replace a connected group of active GOL instances in one
Gateway transaction. This supports a module upgrade where a relation
and its participants must change together, including cyclic references.
The operation uses the same [authorized instance contract](plugin-instances.md)
as a single write. It never gives a worker access to a retired generation.

## Preparing an upgrade

1. Before publication, use the authorized read interface to collect each
   instance ID, revision, full body and source definition. Review the
   intended changes and any retained document evidence. Protect this
   temporary material under the same policy as the source records.
2. Include every incoming source of a migrating target, transitively.
   Include outbound targets unless they already have the exact destination
   generation. An inaccessible participant or a missing grant means the
   upgrade cannot proceed as planned. Resolve access and size limits before
   publishing a new generation.
3. Publish through Registry with its expected source revision and generation.
   Use `describe` to resolve the exact destination definitions. A retired
   definition only serves as a compare-and-set precondition. Publication
   and instance migration are separate operations. During that interval
   stale heads remain stored and ordinary reads of them fail closed.
4. Send one full replacement per instance. Keep the instance ID, ontology,
   local symbol and declaration kind. Use a distinct request UUID for each
   replacement. Set `expected_revision` to the observed positive revision,
   `migrate_from` to the observed pin, `definition` to the destination pin
   and `state` to `active`. Supply the complete reviewed body. No value or
   authority is implicitly copied from the old row.

## Wire contract

The selector uses the current activation revision. Gateway resolves the
durable installation and namespace from live authority. Encode the JSON
scalar as a string containing one object with a `replacements` array.
The response contains the admitted new revisions in input order.

```graphql
mutation Upgrade($capabilityId: String!, $version: String!, $revision: String!,
                 $workspaceId: String!, $request: JSON!) {
  migratePluginInstances(capabilityId: $capabilityId, version: $version,
                         revision: $revision, workspaceId: $workspaceId,
                         request: $request)
}
```

The Python host calls `await client.migrate(InstanceMigration(replacements=commands))`
with a tuple of reviewed `InstanceCommit` objects. It validates response
length, scope, revision, definition, state and body against each input.
Worker proposals, creations, retirements and document imports cannot be
submitted as migration members. A group is limited to the approved
`max_nodes` (1 through 64). Gateway checks a 256 KiB serialized request
limit and the Python transport applies its existing 128 KiB limit.

## Atomicity and recovery

Gateway checks every replacement and resolves internal references against
the proposed heads. Each participant, referenced endpoint and surviving
Library file needs independent admission. PostgreSQL uses one forced-RLS
transaction, processes heads in UUID order and validates each predecessor
and transition. It removes the group's old index entries, rejects remaining
inbound edges and reconstructs links against the final heads. Immutable
revisions, live keys, document links and archive outbox entries commit
together. A business key collision, including a transient collision during
a key swap, aborts the transaction. The database work and live commit
checks have a 15-second budget before commit.

Reconcile an ambiguous outcome by resending the identical commands.
Idempotence is per member. All replacements must be new or all must match
the recorded writer, command and current head. Mixing accepted commands
with new ones fails. A later edit requires fresh reconciliation. The
[authorization checks](gol-instance-authorization.md) run again at commit
and the response requires current read access. A denial or timeout after
commit cannot roll back a completed transaction. Registry, SpiceDB and
PostgreSQL do not share one distributed transaction.

There is no automatic conversion, cross-installation move or unbounded
graph rewrite. A group exceeding a limit needs a separate reviewed plan.
Never split a cycle into independently visible writes. Keep the reviewed
inputs until successful reconciliation under the applicable retention
policy.

## Verification

Run the following targets on BuildBuddy.

- `//plugins/tests:instance_sdk_test` exercises malformed plans and
  truncated or reordered responses.
- `//services/gateway:gateway_test` exercises authorization revocation,
  cyclic references, rollback, replay and index reconstruction in the
  Gateway use cases and PostgreSQL adapter.
- `//tests/e2e:plugin_instances_test` exercises a second Registry publication,
  rejected partial migration, complete migration and replay through the
  [Prism operator](../../../tests/e2e/fixtures/prism/README.md).
