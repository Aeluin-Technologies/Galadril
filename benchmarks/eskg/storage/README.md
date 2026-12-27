# Private PostgreSQL and AGE baseline

Run the single test in the authorized BuildBuddy Linux x86-64 workflow, with
Docker in Firecracker. Keep the invocation and its outputs private.

```sh
bazel test --config=ci --config=release --config=ci-benchmark \
  --nocache_test_results --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback //benchmarks/eskg/storage:storage_baseline_test
```

The test creates a fresh database from the image digest in
[fixture.rs](fixture.rs) and calls Vision's [migration entry point](../../../platform/vision/src/galadril_vision/connectors/postgres/admin.py).
There are no fixture tables, new indexes or engine dependencies. Only the
container receives the bootstrap password. The schema and queries use the
fixture application role. Every client must lack superuser and RLS bypass.
Four tables must force RLS. A session without tenant context must see zero
events and a cross-tenant insert must return SQLSTATE 42501.

## What must agree

* [Traversal](traversal.rs) deterministically creates ten tenants sharing
  business identifiers. Each has one root and 32 other entities, 32 events
  and 64 incidences. Each event links the root and a unique leaf. No random
  generator or external input is involved. AGE timestamps count seconds since
  2024-01-01 UTC. The inclusive 16-second cut must yield exactly the first
  16 event IDs in lexical order at one hop and the corresponding 16 leaf IDs
  at two hops. The SQL state projection and the directed AGE paths are
  equivalent **only for this fixture**. AGE predicates explicitly scope
  vertices and edges. Relational RLS alone cannot establish AGE isolation.
  A separate SQL lookup checks the full event key.
* [Recovery](recovery.rs) exercises the installed execution fence, marker and
  result functions. A wrong attempt and wrong admission digest must fail.
  A peer must see no staged event, AGE vertex, outbox row or completed marker.
  Closing the writer connection before commit must admit a retry and expose
  none of the effects. Repeating the operation, committing, disconnecting
  and checking on a fresh connection must expose exactly one of each and
  refuse duplicate admission. The driver receives the commit acknowledgement.
  This models a caller checking an uncertain outcome. It covers neither wire
  loss nor server death, failover, durable external delivery or distributed
  revocation.
* [Contention](contention.rs) resets two same-tenant visible rows before each
  schedule. The hidden transaction holds the advisory lock, inserts one
  uncommitted row and exhausts a one-slot private semaphore. The visible
  writer has its own slot. A shared tenant lock must cause SQLSTATE 55P03
  under a 150 ms lock timeout. Separate synthetic domain keys must allow
  commit while the hidden transaction remains open. Compare the first page,
  keyset cursor, next page, historical rows at a fixed ingestion cut and
  visible row count against the isolated control and a hand-written oracle.
  Ingestion and count proxy availability and progress in this test. They
  do not implement knowledge time, queue isolation or a publication protocol.
  These synthetic roles assume disjoint dependencies. The experiment cannot
  prove timing noninterference or authorize a domain partition.

## Evidence and limits

A successful run produces `storage.json` in Bazel's undeclared test outputs.
Each query has one first observation and 100 subsequent observations on one
connection in fixed order. The first includes preparation on populated
buffers. No cold-cache claim follows. Times include client round trip and
decoding, exclude validation, and use monotonic nanoseconds. Warm percentiles
use nearest rank. Result SHA-256 covers the compact JSON array of ordered
IDs checked at every sample. The separate analyzed JSON plan includes
actual rows and buffers. Review scan types and loops before interpreting
latency. Recovery and lock schedules have one observation apiece. Lock
round trip includes dispatch. Post-lock time includes rollback or committed
write and verification reads.

Database size and cluster WAL positions bracket the workload after provisioning.
Their differences include other cluster activity and cannot measure physical
device writes. Keep the clean client revision, lockfiles, Bazel and compiler
versions, worker image, action identity and uncached remote execution evidence
alongside this artifact. Retain failed invocations even if no artifact was
produced. The test does not authenticate worker quotas, CPU, peak RSS, device
I/O or cold performance. It cannot satisfy the large-scale latency, crash or
storage acceptance gates in the [qualification plan](../../../docs/src/architecture/eskg-research/plan.md).
