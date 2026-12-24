# GOL command, checkpoint and evidence invariants

Audit baseline aab353029. This contract spans pipeline publication, the
delivery journal, GOL admission and native execution. GOL owns flow algebra.
Registry owns the active publication. The worker and Gateway own leases,
authorization, runtime context and durable effects. Kafka records delivery.
Ray schedules computation. No individual acknowledgement commits all of them.

## State and admissible transitions

Let K = (tenant, source object and revision, publication, step, command ID,
input digest) and A = (K, attempt, generation, owner nonce). Distinguish the
logical key K from a particular delivery. Let F be stable authenticated facts,
H the monotone set of observed obligations, L the joined label, t the execution
cutoff and J the durable journal. Not every legacy message carries every
field. Require the authoritative journal and authenticated lineage to supply
missing bindings before reuse.

1. Before accepting work, atomically fence ownership in J. An effect for A
   requires J.current(K) = A, valid lease, live scope, all H authorized at
   the required consistency, valid operation, and destination ≥ L.
   Retry preserves K. A stale attempt cannot renew, write, seal or release
   its replacement. Check the fence at commit, not only before computation.
2. On input, control or diagnostic observation x, update H to H ∪ deps(x)
   and L to L ⊔ label(x) before use. Capacity failure invalidates admission
   without storing a prefix. A public alternative derivation cannot lower L.
3. The wait clock, execution cutoff and retirement window are distinct.
   Accepted(ticket) plus SDK timeout transitions to Pending(same ticket).
   Submission retry requires evidence of rejection. Cancellation or now ≥ t
   removes result eligibility. Neither implies stopped(A). Additional
   settlement time does not extend t. Uncertain execution retains its slot.
4. Unknown actor identity or missing cluster state after restart implies
   quarantine. Recover using generation, creation nonce, actor ID, originating
   job and cluster session. Retirement requires verified drain and exit.
   Successful computation can settle a call without retiring its actor.
5. For durable effect e, recovery requires J.committed(K,e) and the original
   digest, then fresh release authority. Reply loss does not roll back a
   commit. A reply is insufficient evidence of commit. Absent receipt plus
   uncertain cessation must never cause speculative re-execution.
6. Seal only after effects settle. A checkpoint binds scope, original proof,
   result hash and transfer route. Restore verifies these, reopens authority,
   rechecks every dependency, retains H and L and obtains a valid admission.
   Native running evidence additionally binds attempt and capability. It
   grants no independent right to seal, deliver or run another handler.
7. Event time, server policy time, receipt production and lease expiry are
   independent. Compare stable F after reauthentication. Only the valid UTC
   hour may vary in background facts. Evaluate policy using the live server
   hour, preserve admission expiry and history, and reject interactive MFA,
   malformed hours or changes to stable facts. Never turn a lookup timeout
   into an empty set of candidates.

## Regression and recovery map

| Failure and historical change | Owner and durable evidence | Recovery and regression |
| --- | --- | --- |
| Identity deadline or lost denial occurrence, 18cd69a13 | Vision task and command outcome | Preserve error identity and cutoff in application/test_execution.py. |
| UTC rollover during checkpoint replay, 79d1d5ddd | Gateway admission facts and checkpoint | Revalidate with current policy time. gateway_test exercises all hours and invalid contexts. |
| Repeated ancestors or dictionary explosion, 2a4d4610d | Gateway signed dependency graph | Expand exactly before live checks. gol_receipts_test covers 57, 58, 80, 96 and 160 rows. The last case exceeds inline capacity. |
| Accepted call loses waiter, 76fe9ab0a | Ray controller and actor journal | Keep reference until settlement. test_bridge, test_managed_ray, process_test and ray_runtime_journal_test cover distinct failure points. |
| Commit before reply loss or stale attempt, c48e35731 | Vision ledger, capability and result checkpoint | Read the fenced receipt and reauthorize. vision_test and ledger_postgres_test exercise workers and persistence separately. |

Inspect [controller ownership](../../../platform/vision/execution_adapter/README.md),
[Gateway recovery](../../../services/gateway/src/application/usecases/gol/host/checkpoint.rs)
and [Vision binding](../../../platform/vision/rust/src/application/gol/service/checkpoint.rs).
Tests of individual transitions do not establish linearizability across
services, failover availability, physical cessation on a lost node, or
end-to-end exactly-once effects.
