# Recovery of one admitted scientific execution

Private qualification only. No broker, delivery, production migration or
legacy cache fallback. The host owns the authenticated original command,
the independent current pin, the reviewed dossier and every live permit.
A worker may finish an existing activation. It cannot authorize itself,
run another computation or create a missing execution.

Let C bind the original tenant, step, revision, command, correlation,
admission, payload and cache key. Let H be a settled journal head with
no pending correction. Every recovery transaction must establish

    authorized_read(C,H) ∧ authorized_action(C,H,operation)
    ∧ verified_proof(C,H) ∧ original_attempt ∧ exact_effect(C,H)
    ∧ legal_transition(before,operation,after).

Hold the journal domain before the execution row, require both permissions
at lock acquisition and at commit, and keep the result private until commit.
The journal read alone grants no permission to mutate a worker. For a lookup
without admission, authenticate the original independently and compare the
incoming payload and coordinates. An admission rotation cannot take over a
prepared result. A new broker attempt cannot inherit the original effect.

| Durable state | Permitted operation | Interrupted work |
| --- | --- | --- |
| Running with exact bound effect | After expiry, take a fresh lease for the same attempt. Renew only with a live token. | Recover the receipt without dispatching a provider. |
| Prepared | Under a live fence, stage the exact worker envelope once. The result must project the original record and the sealed receipt. | Reclaim after expiry. Reuse identical staged bytes and the original admission for checkpoint issuance. |
| Completed | Commit only the staged bytes and a Gateway checkpoint, clearing staging. | Recheck the journal and restore the checkpoint against those bytes. Never issue another completion. |
| Superseded, pending correction, stale epoch, missing or inconsistent half | Refuse, including on ambiguous acknowledgement. | Require reconciliation by the owner. |

The original anchor, scope, attempt and receipt are invariant in all rows.
The ordinary ledger has no domain visibility. Only the private qualification
host may compose a recovery. A controlled authority and an in-process sink
can test the worker protocol, including refusals between calls. They cannot
establish distributed revocation or durable external delivery. Those gates
remain closed. No Gateway call occurs inside a PostgreSQL transaction.

## Checkpoint and observed lineage

Each local recovery handle starts with an empty observation history. A
running envelope may precede the result. A staged completion or a replay
can start directly with the result. Both paths must observe a checkpointed
result followed by exactly one completed lineage envelope. Failure, a
missing terminal observation and any out-of-order publication prevent a
successful return.

The observer compares the decoded result with the durable checkpointed
wire under the authorized transaction. Only after that transaction commits
may the local session remember its event key. The lineage check independently
reconstructs the expected envelope from the admission and this key, including
the original causation reference, attempt, correlation, step, attributes,
destination and deterministic lineage key. Running has no output. Completion
has exactly the observed result as output. An observation timestamp has to
round-trip in the wire format but carries no proof of freshness.

A refusal between result and lineage leaves the durable completed row in
place. A new handle must restore the same checkpoint and pass both current
authorizations again. The local observation sequence is discarded when the
handle returns. It cannot certify delivery, revoke an earlier result, or
make the two checks one transaction.

The `vision_test` suite includes a literal causal envelope and independent
changes to the references, scope, attempt and transport metadata. The
`atomic_test` suite checks denial at terminal lineage after a result check,
then restoration without issuing another checkpoint. Its authority and
Gateway port are controlled fixtures.

The recovery test uses the same 60-second lease as the activation test.
The previous eight-second lease could expire inside the 15-second
contender rendezvous or during a later checkpoint call. The test still
waits for PostgreSQL to observe each expiry, with 20 seconds of additional
time for observation. It never advances the server clock or rewrites a
bound lease. After the result permit refuses access, a separate scoped
transaction checks that the original prepared bytes were committed and
staging was cleared. A lease failure before that permit is a test failure.
The runtime lease policy and the timeout on the contenders are unchanged.
