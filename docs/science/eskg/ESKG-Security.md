# ESKG v2 admission and release

Draft 2.0, revision 1. This profile extends the
[existing controls](../../src/architecture/eskg-memory.md#authority-before-computation).
It defines conditions for qualification. The current host has no
demonstrated common fence across all of these authorities.

Apply [selection integrity](ESKG-Selection-Integrity.md) and
[site authority](ESKG-Selection-Authority.md) before constructing the
operation's snapshot. A readable passage without a selection grant must
not consume a slot, even at zero mass. Structural uses need their own
approval independent of the cited record.

## Observable contract

Let A(p,c,o,H) be the history of complete authorized projections and
effective decisions on permitted data and the requested operation o for
principal p and context c. Align histories at externally specified steps
including admission and handoff. Include
permitted facts and controls, current rights to historical evidence and
authorized membership changes. Exclude unrelated policy epochs, private
counters, cache state, internal denials, invalidations, scan counts and
internal scheduling. A denied edge must leave A unchanged. Fix query q, approved
configuration k and random tape r. Require

    A(p,c,o,H) = A(p,c,o,H′)  ⇒  T(H,q,k,r) = T(H′,q,k,r).

T includes returned bytes, scores, ties, citations, explanation, identifiers,
pages, opaque cursors, counts, status, warnings, failure, truncation,
notifications, externally visible effects and data sent to processors.
Generate public keys and random draws by authorized stable occurrence and
stage. Authenticate continuation scope, authorized position and visible
view commitment. Reauthorize each page. Couple token randomness across
paired tests. Never mask deterministic fields. Never derive visible
order or identifiers from a tenant-wide sequence.

A sufficient argument for deterministic kernels is induction over stages.
Equal projected inputs give equal initial state. Each stage reads only
that state, admitted dependencies, k, q and its assigned tape, hence yields
equal next state and emissions. A hidden mutation must be a stuttering
step in this projected execution. Cache reuse must refine the same
transition. This conditional argument does not establish host isolation,
physical timing independence or the behavior of an external generator.

## Admission boundary

1. Gateway authenticates principal, workload and delegation and resolves
   tenant, installation, owner, workspace, ledger, purpose, operation,
   source universe, destination and program pins. Reject caller authority,
   untrusted path overrides and stale deployments. Distinguish discovery,
   definition access, instance read, join, inference, transfer and write.
2. Enforce composite tenant keys, PostgreSQL RLS USING and WITH CHECK,
   non-owner non-BYPASSRLS application roles, transaction-local tenant
   context and pool reset. Require live SpiceDB and applicable Cedar checks,
   GOL IFC and Gateway effect permits. Apply equivalent isolation to graph,
   vector, blob, queue, ledger, worker and model state.
3. Build the authorized universe independently of hits. Select the actual
   head at the recording cut before considering its eligibility. An
   inaccessible successor cannot resurrect an older permitted revision.
   Require a retirement transition authorized for the previous audience
   or reject the write. A secret update may neither suppress nor
   resurrect a visible row silently. Historical access always
   uses current rights.
4. Admit endpoints, participation, properties, selectors, provenance,
   control reads and all required tuple members together. Restricted
   search operates over an explicitly approved projection. A complete
   proof partition with any unavailable required authority yields uniform
   unavailability. Never interpret a withheld premise as absence.
5. Apply visibility before candidate generation, blocking, counting,
   sampling, limiting, graph expansion, seed selection, normalization,
   reranking, model selection and context creation. Verify enforcement
   under actual plans and index implementations. A post-filtered ANN
   search can traverse a forbidden neighbor. A filtered BM25 result can
   still depend on hidden document frequencies.

Use exact admitted scans as oracle. Build degree totals, vocabulary,
centroids, postings, ANN topology, summaries and learned parameters solely
from admitted inputs or approved public artifacts. History-sensitive
indexes require equivalent admitted construction histories or canonical
rebuilds. Isolate caches by effective scope, operation, destination,
projection history, temporal cut, model, profile, tape and dependency
manifest. Reauthorize before reuse. An immutable decoder cache grants no
permission. Discard forbidden warm state before consulting it.

Join GOL obligations over every contributor, including rejected hypotheses,
earlier revisions, empty sets, competing scores, truncation decisions,
training dependencies and prior state. Retain the complete manifest even
on an empty result. A shorter public witness cannot downgrade a private
calculation. Recompute from the approved partition when independently
authorized. Private audit records retain causes under separate access.
Emit bounded telemetry without sensitive values, backend keys or identifiers.

## Fence protocol

The effect owner and all mutation paths must share a serialization
mechanism. One admissible implementation uses ordered shared guards over
relevant authority domains and exclusive guards for mutations. Include
policy changes, relationship writes, delegation expiry, deployment,
source revocation and destination controls. If any authority can change
outside the mechanism, withhold this profile.

| State | Transition and guard |
| --- | --- |
| Admitted | Pin complete private obligations, dependencies and applicable generations. Carry cancellation to workers. |
| Staged | Keep provisional output and cursor private. Recheck before any independent transfer, including model calls. |
| Guarded | Acquire all required guards in canonical order. Verify current credentials, time validity, policy, source and destination, full obligations and exact effect digest. Bind an effect permit. |
| Released | Linearize one irreversible handoff or commit while guarded. The sink must reject stale fencing tokens and expired authority at acceptance. Record the scoped receipt. |
| Discarded | On failed verification, cancellation before handoff or stale dependency, destroy staged output, derived state and pending effects. Return a uniform permitted failure. |
| Unknown | On lost acknowledgement query the effect journal under fresh admission. Prevent duplicate issuance until settlement. Never infer rollback. |

A revocation acquiring exclusivity first prevents the handoff. If handoff
wins, its already disclosed bytes cannot be recalled. Revoke subsequent
pages, stream chunks and follow-on work independently. A queued outbox
entry authorizes no later transfer. A lease that expires before acceptance,
a minimum consistency token or separate final checks cannot close the race.
A receiver that cannot enforce the fence cannot participate.

Keep progress per authorized projection. Hidden writes must neither expire
cursors nor force a visible replay, timeout, fallback or quota debit.
Provision isolated queues, capacity, ledger and cache budgets or an
equivalent deterministic path. Compare wall time, queue delay and shared
resource contention separately. A measurable timing channel needs its own
mitigation and review. Hidden load changing visible status fails the
functional property even if latency itself is outside T.

## Required adversarial evidence

Start each pair from different raw histories and exercise admission.
Identical prepared inputs alone test determinism. Pair cold, warm, evicted
and restarted executions at every cut, including full foreign queues. Compare transcript
bytes, admitted keys, seed arrays, prompts and sink effects. Require zero
unauthorized releases and zero transcript differences under equal A.

* Insert 256 denied rows ahead of an eligible result, a denied 1,025th
  link, a hidden high-degree hub, frequent terms and a near vector. Add
  a duplicate passage with different rights. Verify identical ranks,
  normalization, truncation, cursors and reader inputs.
* Change a protected identity split, an unrelated tenant and a broader
  user's cache. Reuse a database connection with missing and foreign
  context. Attempt a cross-workspace join and a foreign write.
* Revoke a discarded competitor during ranking and a source during
  inference. Pause at each fence transition and exercise both serial
  orders, lease loss, deployment change, network failure and process
  restart. No stale score, model context or cursor may escape.
* Crash before and after checkpoint publication and effect acceptance.
  Replay a duplicate and a conflicting command. Restore an older snapshot
  under narrower rights. Check the sink journal and every emitted chunk.

The [audit](../../src/architecture/eskg-research.md) identifies concrete
host paths. In addition, at f68aca1f4, Gateway
`application/usecases/explore.rs:179–192` passes a limit to the neighbor
query before per-node filtering. Characterize with a denied neighbor
ahead of a readable one. A passing isolated kernel cannot qualify this
adapter.
