# Vision sink recovery under writer death

This private control qualifies the **existing Vision database transaction**
under client process loss. It exercises the installed
[lease and journal functions](../../../platform/vision/src/galadril_vision/connectors/postgres/sql/005_execution_lease_fence.sql)
through SQL and AGE. It does not qualify a complete incremental engine or
the [later publication protocol](../../../docs/src/architecture/eskg-research/plan.md).

Use the authorized remote workflow on Linux x86-64 with Firecracker.

```sh
bazel test --config=ci --config=release --config=ci-benchmark \
  --nocache_test_results --spawn_strategy=remote --strategy=TestRunner=remote \
  --noremote_local_fallback //benchmarks/eskg/recovery:recovery_test
```

The [shared fixture](../storage/fixture.rs) provisions one disposable database
per run using the Vision migrations, a pinned image and the application role.
The target checks synchronous commit and fsync. Its only schema preparation
after provisioning is creation of the Event label in the fixture graph so a
reader can inspect the graph before the first write. Each case uses a new
claim, connections for the writer and contenders, and a fresh writer binary.
The test kills and reaps only its own child via its process handle. It never
signals database processes or looks up an operating system process by ID.

## Schedules and expected outcomes

The fixed order is seed 0 through 99. Integer division by ten selects the
interruption point. The remainder selects the tenant and a batch of two
through eleven rows. Business identifiers repeat across tenants. The global
execution primary key includes the synthetic tenant in its value. Each case
uses a distinct request, and the final pass revisits all 100 requests in the
same database. There are ten interruption points, each with ten distinct
tenant and batch combinations. They are deterministic schedules with shared
database history, without any assumption of statistical independence.

| Seeds | Last completed action before SIGKILL | Exact retries applying the effect |
| --- | --- | --- |
| 0–9 | Lock the execution fence | 1 |
| 10–19 | Stage the effect marker | 1 |
| 20–29 | Insert the first event of a larger batch | 1 |
| 30–39 | Insert all events | 1 |
| 40–49 | Write all entity states | 1 |
| 50–59 | Create all AGE event vertices | 1 |
| 60–69 | Write all outbox rows | 1 |
| 70–79 | Journal the effect result in the open transaction | 1 |
| 80–89 | Commit with the reply withheld from the writer | 0 |
| 90–99 | Receive the database acknowledgement before returning to the caller | 0 |

[The controller](schedule.rs) waits for the child's pipe checkpoint, verifies
that an independent read sees no pending effect and starts three contenders.
It requires PostgreSQL to report blockers on all three backend sessions
before allowing a commit or killing an uncommitted writer. The two exact
contenders lock the execution row and inspect the admission, marker, journal
and projections under that lock. Only an absent effect may be applied. A
changed admission must be refused. The acquisition order is unconstrained.
The 30-second case timeout and 720-second overall timeout fail closed.

For seeds 80–89, one ephemeral loopback connection carries only the fixture
writer's database traffic. After the staging checkpoint the controller
forwards the commit request and withholds all replies. A separate observer
must read the full committed result before the writer dies. No wire data
is saved. For seeds 90–99 the controller instead waits for the child's
post-commit pipe checkpoint. Contenders can finish before SIGKILL in both
committed schedules. Each termination must report Unix signal 9.

[The oracle](oracle.rs) derives the ordered identifier and ordinal lists
from the seed. It compares all matching event, state, vertex and outbox
records including multiplicity. It checks event and state types and time,
the state entity and absent geometry, outbox array contents and attempts,
the claim identity and lease fields, marker transaction ID presence and
exact result object. A repeatable-read transaction opened before staging
must still see the initial state after the race. Its next transaction must
see all effects. The final sweep checks every request again.

## Private evidence and exclusions

The successful test's undeclared output `storage.json` contains the pinned
database image and one entry per seed. Expect 100 SIGKILL terminations,
300 blocked contenders across the schedules, 80 retry applications, 120
exact reconciliations and 100 refused changed admissions. Recovery time
measures wall-clock nanoseconds from initiating SIGKILL through the final
fresh read in that case. It excludes time already spent on pre-kill commit
and reconciliation. Retain failed invocations and seed context as well as
the clean revision, toolchain and remote execution evidence. A failed
case aborts the run before publication of a complete output.

The admission is a deterministic fixture commitment. The claims, outbox
tuples and credentials are synthetic. The test does not send authorization
tuples or qualify external delivery, producer authority, full payload
canonicalization, cross-grant replay, lease expiry, service restart,
PostgreSQL process loss, machine loss, replication or failover. It does
not measure cold recovery or end-to-end availability. The database server
survives all 100 application writer deaths.
