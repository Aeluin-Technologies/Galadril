# ESKG v2 implementation roadmap

Draft 2.0, revision 1. This plan refines the
[existing stages and P2 gates](../../src/architecture/eskg-memory.md#interfaces-and-implementation-order).
At f68aca1f4 the [audit](../../src/architecture/eskg-research.md) and
[benchmark protocol](../../../benchmarks/ESKG.md) are starting evidence.
No item below is certified by this specification.

## Independent Rust slices

After scientific and technical cross-review, freeze the shared record and
port fixtures. Use separate worktrees and signed commits. The coordinating
owner alone edits workspace manifests, locks, shared build metadata and
cross-slice harnesses. Reserve three new package directories below
`platform/eskg/`. Each owner edits only its own directory including
local BUILD, Cargo manifest, Rustdoc, tests and proof modules. Paths and
symbols below are proposed. Reuse an existing validated type when available.

D1 publishes the minimum interface first. D2 and D3 can independently
write oracle tests against the agreed vectors. Both import only D1 value
types and application ports. Keep D2 and D3 independent of each other.
The host composes them through change records. Add a dependency gate
forbidding domain or application imports of adapters, service crates and
transport types. Keep semantic validation with the GOL owner. Fixture
validators exercise port behavior only.

### D1 · core

Own `core/`. Start with a failing round trip of the parity tuples and
a moved interval that wrongly resurrects a predecessor. In
`domain/identity.rs`, `incidence.rs`, `time.rs` and `revision.rs` implement
fallible scoped Ref, exact and at-cut addresses, RoleOccurrence, Extent,
RevisionHead and EditBatch. In `application/ports.rs` define binding
validation, admitted snapshot, complete change, typed influence and
cancellation contracts. Implement pure plan_edit and select_at with a
sorted in-memory reference history.

* Generate repeated and permuted roles, unsupported units, wrong kinds,
  stale pins, cross-tenant addresses and concurrent edits. Reject mixed
  tuples and a second successful successor.
* Compare every recording cut with independent replay after replacements,
  gaps, splits, merges and withdrawal. Cover point boundaries, unknowns,
  maximum instants and forecast availability. Preserve competing reports.
* Target Verus obligations for unique successor under successful expected
  head comparison, head selection before time filtering and disjoint split
  coverage. State the host atomicity assumption explicitly.

### D2 · associative projection

Own `associative/`. First fail a duplicate-text fixture with different
events and a hidden hub that changes a retained score. Implement
`domain/channels.rs`, `incidence.rs`, `walk.rs` and
`application/recall.rs` over borrowed admitted records. Emit typed scores,
ordered occurrence witnesses and influence records. Add versioned snapshot
and delta support for postings, row totals and exact vector segments.
D2 owns index contents and deterministic reconstruction. D3 schedules
affected generations.

* Compare sparse iteration to an independent tiny rational linear solve
  for convergence and to ordered cold iteration for finite output.
  Test restart 1 and 0.15, zero seeds, dangling rows, ties, self-loops,
  nonfinite weights and disjoint temporal hops. Retain the declared
  termination profile. Never use a tolerance as evidence of byte equality.
* Compare every layer after corrections and deletion. Recompute affected
  destination reductions in canonical order. Restart when rights change.
  Check budgets and cancellation before emitting any result.
* Keep upstream HippoRAG at d5c8329422e0a0b834a15874545cb6a74b4f9b26,
  the extracted reference kernel, hosted Scribe and native results
  independently labeled. Record actual dense fallback. Preserve 256
  passages and 1,024 links in the bounded comparator.
* Target Verus obligations for bounded indexing, admitted edge endpoints
  and conservation under exact normalized rows. Numerical error in the
  actual floating-point implementation needs separate evidence.

### D3 · incremental maintenance

Own `maintenance/`. Start with a failing first insertion into an empty
window and loss of the last external root of a cycle. Implement
`domain/influence.rs`, `subscriptions.rs`, `frontier.rs` and
`application/maintain.rs`. Index incoming and reverse references. Match
old and new selector ranges, consolidate signed occurrences and invalidate
affected components by kind. Emit a bounded rebuild plan where locality
is unproved. Invoke owner ports for re-evaluation and verification.
D3 never implements an alternative GOL deductive engine.

* Differentially replay additions, corrections, expiry, deletions and
  bridges between components. Compare signs, depths, witnesses,
  alternatives and projection outputs to a cold current-cut run. Compare
  custody, history, dirty sets and release to independent operation replay. Preserve a surviving
  diamond path while removing its withdrawn explanation.
* Inject duplicate, conflicting, missing and out-of-order batches, stale
  completions and interruption on each side of publication. Restart from
  a checkpoint plus contiguous suffix. Require one effect per scoped key.
* Target Verus obligations for nonnegative consolidated multiplicity,
  gapless frontier advancement and reverse reachability over a finite
  snapshot. Prove coverage of newly matched selectors separately.

## Cost and qualification ledger

Let N count revisions, I incidences, J influences, H grounded support
occurrences, W subscriptions and V visibility classes. Let n and m count
admitted walk vertices and arcs, T iterations, P vectors and D dimensions.
These are planning bounds, excluding external assets, authorization,
verification, serialization and recovery unless stated.

| Operation | Cost driver and required comparison |
| --- | --- |
| Store and append | O(N+I+J+H+W) logical entries before replicas. With bounded keys and B indexed entries, k roles and j inputs add O((1+k+j) log(B+2)) tree work before validation. Compare contention at the tenant head. |
| Select and replay | Indexed line lookup O(log(N+1)) plus fetched rows. A checkpoint every b edits per line bounds its following suffix to b−1 edits only when complete. Measure whole-cut closure and historical retention. |
| Walk and search | O((T+1)(n+m)) including final residual evaluation and O(n+m) working space. Retained layers add O(Tn) per query. Exact vector scan costs O(PD) before top-k. Per-view indexes can approach V copies. |
| Invalidate | Indexed interval stabbing O(log(W+1)+hits) for the applicable keyed partition. Reverse traversal costs reached vertices plus arcs. A bridge, IDF or degree change may require the entire projection. |
| Re-evaluate | Grounding v variables over d values can enumerate d^v substitutions per rule. Alternative environments can grow exponentially. Measure complete verification and fallback, including refusals. |

Freeze code, data digests, licenses, train/test boundaries, seeds, profile,
hardware, concurrency, limits and failure accounting before evaluation.
Scale beyond fixtures across skew, arity, history depth, permission
fragmentation and correction rate. Compare identical streams against
full replay. Record cold and warm latency distributions, throughput, CPU,
peak RAM, index, projection, trace and certificate bytes, verification
time, insertion, correction, deletion, recovery, lock waits and
synchronization. Select any crossover on development workloads. Consider
Ray only after measuring saturation and end-to-end benefit including
transfer and recovery. Keep existing engine limits.

Run the registered LongMemEval S/M comparison and a distinct LongMemEval-V2
trajectory study. Include HotpotQA, MuSiQue, temporal correction streams
and multimodal region grounding. Report Recall@k, MRR, nDCG, joint support
recovery, source revision and selector fidelity, abstention, answerable
coverage and stale answers. Preserve failures and separate policy refusals.
Hold out answers and provenance labels from all engines.

## Promotion and recovery gates

1. Require property tests, differential oracles, malformed-input fuzzing,
   mutation tests, independent review and a proof ledger distinguishing
   proved lemmas, assumptions and executable coverage. Use BuildBuddy
   exclusively for Bazel targets, coverage, engineering gates and
   `bazel test //...`. Record exact pins and invocation evidence. Use
   upstream GitHub Actions for standalone GOL qualification.
2. Before service integration, pass the [paired security vectors](ESKG-Security.md)
   against isolated kernels. Require zero hidden influence, invented
   citations, stale publications and semantic mismatches. Resolve GOL
   capability gaps through the released compiler and verifier. Retain
   the 16-revision custody bound and reject revision 17 until verified
   checkpoints exist. Keep v1 causal writes within the existing atomic
   permit envelope.
3. Late host work must exercise real RLS, pooled connections, live
   authorization, effect fences, storage recovery, SDK compatibility,
   Registry linkage, Vision composition, Gateway receipts and knowledge
   lifecycle. Missing fence participation, incompatible proofs and
   unverified extraction completeness block promotion.
4. Capture changes at a consistent source snapshot before idempotent
   backfill. Preserve v1 direction, nullability and original clocks.
   Quarantine unknown mappings. Reject cuts before available history.
   Shadow reads at identical admitted cuts and reconcile every delta.
   Switch one installation only after independent review and a rehearsed
   restoration. Keep one writer. Roll back to a compatible reader with
   preserved current revocations, tombstones and committed suffix.
   Withhold unavailable views when the older reader cannot represent
   new evidence. Never reset durable graphs automatically.

## Scientific and technical cross-review

The independent drafts agree on revision-first selection, joint temporal
realizations, complete incidence, the default statistical cut and live
release fences. Apply these clarifications from the review against draft
2 of the common scientific contract.

* [Theory](ESKG-Theory.md) and [data model](ESKG-Data-Model.md) allow
  literal role values only through a verified GOL contract. They do not
  automatically create graph vertices. Preserve original terms and role
  and argument ordinals through equality rewriting.
* [Retrieval](ESKG-Retrieval.md) fixes the first passing residual test
  from t = 0 through the limit inclusive. D2 pays for the final test.
  On exhaustion abstain unless the profile permits marked approximation.
  Warm replay must match the cold stopping step and visible bytes.
* [Maintenance](ESKG-Incremental-Reasoning.md) distinguishes logical
  alternatives from mandatory computational influences. D3 compares
  current semantic results to cold evaluation and historical obligations
  to independent replay of the same operations. A revoked prior witness
  may prevent reuse even where a new computation succeeds. Exclude fresh
  receipt IDs and processing times from convergence.
* [Security](ESKG-Security.md) requires paired raw histories through
  admission. Replaying equal prepared arrays tests determinism only.
  Host isolation, release serialization, checkpoint verification and
  scientific performance remain open qualification work.
