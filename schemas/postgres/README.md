# PostgreSQL migrations 🐘

`gateway_migrations/` is Gateway's canonical SQL migration history.

The database images provision `galadril_app` as `NOSUPERUSER NOBYPASSRLS` with
`CREATE` on the application schema. Gateway applies these migrations with that
same constrained identity through its embedded SQLx migrator during startup.

Every new tenant table must:

1. contain a non-null `tenant_id` in its primary or unique identity;
2. enable and force RLS;
3. define both `USING` and `WITH CHECK` against
   `NULLIF(current_setting('app.tenant_id', true), '')`;
4. revoke public access and grant only required operations to `galadril_app`;
5. have real Postgres tests for missing context, two-tenant reads and writes,
   concurrent pool use, rollback, and connection reuse.

Application code obtains tenant data only through `Database::tenant`, which
begins a transaction and installs `SET LOCAL` context before returning it.
Global data must live in a table without `tenant_id` and is queried explicitly
through `Database::system`; this path cannot see tenant-owned rows through the
normal application role.

## GOL instance transactions

Gateway migration `202612120001` stores authoritative immutable revisions.
`gol_instance_heads` selects the current revision and enforces a unique
active business key per ontology and symbol. The head, reverse reference
index, Library links and archive outbox change in a single transaction.
Durable installation, capability, workspace, personal or project owner and
tenant form the RLS namespace. All five settings are transaction-local.
A missing dimension hides the namespace. A fresh installation receives
a new namespace. Migration `202612130011` adds the authenticated writer
for replay checks and audit. Prior personal rows retain their immutable
payload and use their owner as writer.

A full replacement proposes revision N+1. The unique revision and request
constraints serialize competing writes and retries even on creation.
A retry must match the entire JSONB record and previous migration pin.
Replays still pass the live commit guard. The adapter locks the old head
for update, runs the canonical transition check and locks referenced heads
and Library files for share. Endpoint types and generation pins must match.
Retirement removes outgoing links and refuses live incoming links. Version
changes also require removing incoming links first. At a fixed module
version, migrate targets before sources. Until both pins agree, Gateway
denies traversal. Independent revisions do not implement a distributed
transaction with Registry or external policy services.

A document link references a ready Library file. Expiry never extends
retention. File deletion cascades to the live reverse index while the
original revision retains its opaque evidence identifier. Applications
must check current document authority on every disclosure. The archive is
a private derived copy and never supplies permissions or a second head.

The Gateway integration test
`transactions_isolate_revisions_and_recheck_authority` exercises the real
migration chain and role, including rollback, concurrent CAS, scope changes,
archive lease expiry, idempotency, exact matching and reference integrity.

## Embedding migration order

Apply Gateway migrations through `202612120005` before restarting Vision.
Migration `202612120004` partitions passage features by space and records the
index execution. Migration `202612120005` lets the evidence sink omit both
legacy vector fields. Their paired constraint rejects a vector without its
profile or a profile without a vector. Existing pairs remain unread by search
and are cleared when the passage is next written. Vision owns its separate
entity migration. See [embedding profiles](../../docs/src/architecture/embedding-profiles.md)
for the reindexing sequence and search implications.
