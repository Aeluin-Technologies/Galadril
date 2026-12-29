# Vision checkpoint recovery under live Gateway authority

Run the private unit target `//platform/vision/science/live:checkpoint_test`
and explicitly request `//tests/e2e:study_recovery_authority_test` on a
BuildBuddy Docker executor. The latter uses the existing disposable streaming
scenario. It requires the isolated test tenant and must never target a deployed
system. No service image or worker configuration is modified by this package.

The experiment generates 30 synthetic observations with a measured common
cause and six decoys. The study declares its graph. It exercises the existing
deterministic ingestion fixture and signed Amarth study path. It makes no
claim about discovery accuracy. The client captures the original handoff
during authorized dispatch and reconciles the signed study with a completed,
sink-committed PostgreSQL execution. Its original UTF-8 result and proof bytes
supply commitments. Gateway must verify the original checkpoint independently.

The test requires a live transfer permit, explicit HTTP 403 responses on
changed result bytes, proof bytes and tenant, and a restored context after
Gateway restart. It then removes the fixture user's administrator and member
relations in SpiceDB. It checks execute permission independently, requires
both an already opened context and a fresh restore to fail, restores the
relations and requires transfer to work again. The test closes unused permits
without a second Kafka delivery and checks that the persisted row is unchanged.
An outage or malformed response fails the test.

This scenario exercises the existing Vision execution ledger. The private
ESKG v2 study worker has an additional admission contract. A matching
same-tenant, same-study verified dossier and a live recovery authority for
that journal are still required. The separate Rothamsted fixture has a
different tenant, purpose and study. Its receipts cannot authorize this run.
No v2 publication, distributed commit, or production readiness follows from
a successful probe.
