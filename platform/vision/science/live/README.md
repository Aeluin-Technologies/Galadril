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

## Per-study reader withdrawal

The manual `//tests/e2e:study_reader_scope_test` uses the same study setup
as recovery. Run it in a different disposable environment. It checks the
source, successful cache entry, symbol and instance together before
changing any grant. The direct SQL check is a fixture observation and
carries no authorization. All analytical requests go through Gateway.

The original principal keeps tenant membership and ownership of the
ontology. Remove tenant administration, establish the owner's baseline,
then replace instance ownership with one explicit reader grant. Check
that write is gone while the study remains readable. Remove only that
grant. Effective access must now disappear. Both a complete query and
one carrying the last snapshot must fail at the requested field with
one explicit refusal and no partial page. Restore the grant and require
the identical projection and unchanged delta. Restore the initial
relationships in reverse order and check the final baseline. A service
error, an expired token or a failed prerequisite is never evidence of
withdrawal. Cleanup requires a live connection. Discard the isolated
environment if interrupted.

The reader edge also permits transfer. This scenario checks reads only.
It does not compare two studies, remove all ontology rights, or attest
the absence of in-flight deliveries. The private
`//platform/vision/tests/causal/offer:test_study_offer` independently
reconstructs a UTC one-state-per-tick selection on the adjusted profile.
It rejects collisions, repeated identifiers, mixed entities, missing
scalars, unsupported profiles, nonzero offsets and divergence from
the native grid. A single local consumer may take the witness. The
witness conveys no authority, cannot establish upstream custody and
never authorizes publication to ESKG v2. The operational path still
requires a verifier of the original evidence and a live authority
for this exact study.
