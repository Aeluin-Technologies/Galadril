# ESKG v2 · Incremental reasoning and replay

Proposed maintenance contract for [typed histories](ESKG-Theory.md) and
[associative retrieval](ESKG-Retrieval.md). It extends the existing
[correction and proof design](../../src/architecture/eskg-memory.md).
The algorithms below define reference behavior and obligations for each
owner. GOL owns deductive execution and proof checking. No parallel rule
engine or independent publication pointer is authorized.

## Specification of an update

For a fixed query family and approved configuration, let C(A) be the complete
cold result from the canonical admitted projection A, with pinned randomness.
For a successor projection A′ and admitted edit Δ require

```text
materialize(maintain(state(A), Δ, A′)) = C(A′)
```

Here materialize and C compare current-cut semantic contents, including
occurrence multiplicities, signs, all supports, first witnesses, explanations,
scores, order and solver status under the same pins. Cross-review with the
[architecture](ESKG-Architecture.md) requires a second oracle. Compare
history, effective obligations, custody, release decisions, errors and public
progress against independent replay of the same operations. A revoked former
alternative can block historical reuse even if a fresh solve is authorized.
Keep implementation diagnostics and retry identities private. Fresh authority
is required even on a no-op. Invisible writes produce no observable transition.
A repair that cannot establish this equation must use cold evaluation before
serving. An unavailable complete cut yields a uniform refusal. Never serve a
mixture of old and new results.

Store direct incoming edges (input Ref, consumer Ref, kind, site, group)
and rebuildable reverse postings within scope. Order conjunction members
by site for logical supports only. Only there do different groups record
alternatives. Competitors, selectors and population controls stay mandatory. Record actual data and
control reads even when absent from the shortest explanation. Every set
read registers its definition, authorized partition, key range, predicate,
roles, time predicate, completeness frontier and generation, including
an empty result. A new qualifying arrival has no old edge to the result.
Index subscription matches on both sides of edits. When indexability is
unknown, invalidate the full affected authorized partition.

| Kind | Unit of repair and limit |
| --- | --- |
| Provenance | Observation → extraction → assertion or feature. Include raw selectors, calibration, mapping and run ancestry. Successor history and run ancestry are well-founded. Preserve roots across derived copies. |
| Logical | A signed atom or enabled grounding within a GOL partition. Positive recursion can cycle. A certified component is one provenance result with internal logical edges. |
| Probabilistic | LI-ESKG revises factors, identity alternatives and relation hypotheses. Take the union of affected old and new components, including splits and joins. Shared priors, training, constraints or normalization can couple the entire model. Reuse requires a validated decomposition and solver contract. |
| Causal | Amarth rechecks population, windows, assignment draws, assumptions, structure and identification before estimating. Preserve latent and lagged uncertainty. Require explicit solution semantics for feedback. |
| Associative | Incidences, indexes, degrees, selected neighbors, seeds, walk, fusion, context and reports. Graph returns are allowed. A finite iteration advances one layer per dependency. |
| Execution | Installation, deployment, program, model, resource profile, handoff and release. Schedule checked ports in dependency order. Reject unapproved effect cycles. An ontology reference cycle supplies no execution order. |

A correction to an instrument can change a normalized observation, an
LI-ESKG assignment, the cohort of an Amarth study and a retrieved report.
It can also alter a rule premise through a separately approved projection.
Trace every path. The default cut blocks feedback from that report or study
to its own upstream assignment. A permitted coupled model runs once as a
versioned solver component with one root manifest and stopping contract.

## Transaction, progress and repair

1. Authenticate the expected predecessor, current scope and operation.
   Serialize a successor with all occurrence edits, tombstones, split or
   merge lineage, affected postings or replay record, head and outbox.
   Key retries by scoped operation ID and payload digest. Same request
   returns its recorded outcome subject to fresh admission. Conflicting
   reuse fails. A lost acknowledgement requires reconciliation with the
   effect owner before another attempt.
2. Select a causally closed immutable input vector. For each authorized
   projection consolidate the batch by occurrence before testing support.
   A replacement subtracts the old occurrence and adds its successor.
   Reject underflow, overflow, conflicting duplicates and negative final
   multiplicities. Never cancel across tenants, scopes or distinct citations.
   Recompute membership using head selection before valid-time filtering.
   Schedule expiry and moving window boundaries as explicit changes.
3. Seed a dirty queue from changed inputs, deleted edges in the old graph,
   new edges, changed definitions and old/new selector matches. Include
   time ranges vacated by a move. Traverse old reverse dependencies before
   discarding them. Where a new producer can affect a consumer with no old
   edge, match its subscriptions when the producer emits. Revalidate each
   reuse. On authority loss fence immediately, discard forbidden state and
   recompute only from a new authorized cut. Never model revocation as
   logical negation or inspect a denied old vector to warm a new one.
4. Evaluate independent components in parallel within bounded queues.
   Solve cycles only under the owning semantics. Compare complete outputs
   and controls, replace postings even on equal truth bits and propagate
   changed scientific inputs and dependency commitments. Stop propagation
   only with equality of semantic values, witnesses, explanations and
   effective obligations. Exclude fresh run IDs, processing timestamps and
   opaque receipts from convergence while retaining phenomenon times,
   availability and source pins. Allocate custody once at acceptance.
   Invalidation by itself cannot schedule an effect. Bound work, memory,
   retries and cancellation. A budget exit cannot certify saturation.
5. Stage a coherent generation. Validate all index frontiers, dependencies,
   program and policy pins against the requested cut. Reject stale worker
   tickets. Atomically publish projection state, reverse postings and
   consumer frontier or use a replayable commit record with a single
   visible activation. Serialize each irreversible effect with live authority
   mutations. A worker completion alone cannot advance the visible head.

A snapshot authenticates the full projection, sorted pages, boundaries,
versions, checksums and contiguous frontier. Verify the suffix before use.
A gap, incompatible schema or corrupted index requires authenticated replay
or cold reconstruction. An old generation remains usable only for a request
explicitly selecting it under live authority. Preserve tombstones, issued-key
high-water marks and pinned history across compaction. When erasure prevents
replay, report unavailability under the disclosure contract. A private tenant
sequence, an admitted reader frontier, scientific valid time and a revocation
fence have distinct meanings. No hidden suffix may stall a visible query.

**Why dirty propagation suffices under assumptions.** Condense each qualified
solver into one deterministic operation in a finite acyclic execution graph.
Assume complete read tracking, including control and negative membership,
and exact change matching or a conservative superset. In topological order,
an untouched operation has equal inputs, set memberships, control choices,
configuration and random tape, so yields equal complete outputs. A dirty
operation restores cold equality by its local obligation. Induction proves
the equation through the last consumer. A lost subscription breaks the
premise. For example, inserting the first observation into an empty window
can change a count from zero to one without touching any previous occurrence.
Untracked external state or an unproved decomposition requires a wider rebuild.

## Support maintenance within a GOL cut

For simultaneous rules sort the union of old and new boundary instants.
Evaluate each constant-membership region and point separately, with containing
periods at the point. Keep identical adjacent regions together only when
values, witnesses and lineage agree and no intervening point differs.
Re-evaluate vacated as well as added regions. This construction assumes
slice-local semantics. A rule producing P(t+1) from P(t) can generate
indefinitely many boundaries. Require a separately qualified finite temporal
profile with complete shifted coverage for any such rule.

For a fixed finite dictionary, program, partition, environment and slice,
the following gives a differential oracle for GOL's revision path.

1. Maintain the full set of base occurrence references per signed atom.
   Remove a base membership only when the last such occurrence disappears.
   Let D start with lost base memberships. Traverse every previously enabled
   grounding from any premise in D, adding its head to D until stable.
   Overdelete even heads with other proofs.
2. Let F be the old least closure. Start from (F minus D) union the new
   bases. Re-enable all groundings whose nonempty bodies already hold,
   including alternative supports crossing into D. Propagate new
   facts to saturation. Indexed delta joins may accelerate this step only
   if they also find already-satisfied incoming groundings. A queue of new
   base facts alone misses rederivations.
3. Refresh every enabled (rule occurrence, substitution, ordered premises,
   head) and base citation. Recompute canonical earliest derivation levels,
   using level zero for bases and one plus the maximum premise level for a
   rule. Reject empty bodies in P2. Minimize over proofs and
   break ties by the pinned GOL order. A shorter proof or lost citation
   can change the certificate while membership stays constant.
4. Require the independent GOL checker to validate complete authenticated
   input pages, base inclusion, typed groundings, well-founded first
   witnesses, saturation and all enabled alternatives. Verify canonical
   depths by comparison to synchronous stages. Bind exact pins, dictionary,
   flow obligations and custody separately. A digest alone cannot establish
   that a page or grounding was never omitted.

**Deletion argument.** Every retained atom has an old finite first proof.
If that tree used a lost base, following its enabled heads would place the
atom in D. Thus retained atoms still have a proof from the new bases.
Positive rederivation preserves soundness. At saturation the result contains
all new bases and is closed, hence contains their least closure. This proves
membership equality only. Step 3 and the checker cover the other outputs.
Changing dictionary, rule, equality class or interpreted constants invalidates
this proof of reuse. Rebuild and recertify the affected programs. Keep
original occurrence keys through splits.

**Adversarial sequence.** Let A and B be bases with A→C, B→C, C→D, D→C.
Removing A leaves B,C,D and removes only A's support for C. Removing B
then empties the closure. Counting cyclic supports alone incorrectly keeps
C,D. In a separate run include the rule Z→D from the outset. Insert
input Z while withdrawing B after the removal of A. D remains at depth
one and C at depth two. Never insert a derived predicate as a base. Repeat with two citations for A, opposite
signs and an independent world. Mutate the certificate by omitting one
alternative, reordering a page or presenting a circular first witness.
Require rejection even if membership agrees.

Keep the [Gateway custody reader](../../../services/gateway/src/application/usecases/gol/instances/knowledge/custody.rs)
within its contiguous same-anchor 1–16 row profile. Test 17 as a rejection
until a new checkpoint protocol qualifies. Apply the existing
[GOL prerequisites](../../src/architecture/eskg-memory.md#gol-p2-dependencies-and-rollout)
for sparse templates, verified pages and mixed projects. No arbitrary ESKG
delta log is a certified GOL partition.

## Maintaining the associative projection

Maintain admitted postings, document lengths, term frequencies, temporal
indexes, vector segments, incidence lists, row totals and reverse links.
A single document changes N and possibly mean length, influencing scores
even for absent terms in that document. A deleted neighbor requires finding
the next eligible candidate. Reverse top-k postings cannot discover every
row displaced by a new vector. Renormalize complete affected rows. Invalidate
dependent summaries, both time-bucket paths after a date move, candidate
competition, recognition and model context. Query-specific state is optional.
Default to fresh seeds and a fresh walk over incrementally maintained indexes.

For repeated requests with fully readmitted state, same coordinates and
restart, write r(x) = αp + βPᵀx − x as in [retrieval](ESKG-Retrieval.md).
For a new projection use primes. Direct subtraction gives

```text
r′(x) = r(x) + α(p′−p) + β(P′−P)ᵀx
(P′−P)ᵀx = (Q′−Q)ᵀx + p′(d′ᵀx) − p(dᵀx)
```

If all nodes dangle and x = p, the new residual is p′−p. Updating just
the restart term misses β(p′−p). For a push at u let z = r′(x)[u].
Replace x by x + z eᵤ and the residual by r′(x) − z eᵤ + βz P′ᵀeᵤ.
Removing coordinate z subtracts |z| from the residual norm. Adding the
transition contributes at most β|z|, so exact decrease is at least α|z|.
Include self-loops and negative z. Never clip. Intermediate x need not
be a distribution. Validate outputs and recompute the true residual with
a numerical envelope. A dangling push can cost O(n). On coordinate changes
align only admitted stable keys, drop deleted coordinates, initialize new
ones at zero, renormalize surviving mass and recompute the full residual.
Restart from p′ on empty mass, changed scope, missing lineage, uncertain
alignment or forbidden prior access.

A small residual does not ensure the same visible bytes, order or stopping
status as the canonical cold walk. Use pushes for private diagnostics or
only with an independent proof of output equivalence. For deterministic
reuse on fixed coordinates, cache the cold iteration layers. Their exact
dependency identity is

```text
Δx₀ = Δp
Δxₜ₊₁ = αΔp + β((P′−P)ᵀxₜ + P′ᵀΔxₜ)
```

Recompute every affected destination from new inputs in canonical order,
including unchanged incoming arcs and the dangling scalar. Do not add
rounded differences to old sums. Re-evaluate the residual and first stopping
test at each layer, extending from scratch where a layer is missing.
By induction an untouched reduction has identical operands and an affected
one repeats the cold operations, yielding equal bytes under the pinned
numeric profile. Any change in reduction order or architecture invalidates
reuse unless equivalence is established independently. A dense seed change
may reach every layer.

## Cost model and qualification

| Work | Bound or required measurement |
| --- | --- |
| Persistent dependencies | For N revisions, I incidences, J immediate edges, H support incidences and W subscriptions, O(N+I+J+H+W) entries before payloads, manifests and secondary indexes. A keyed interval stabbing index can match in O(log W + hits). Indexed reachability costs O(visited vertices + visited edges) after matching. |
| Time and logic | Sorting b boundaries costs O(b log b) before up to O(b) slice evaluations. For M signed atoms, G groundings and L body occurrences, indexed counters can saturate membership in O(M+G+L) with direct lookup. A rule with v variables over d values may require d^v substitutions. Verification, depth refresh and paging have independent costs. |
| Association | One exact new D-dimensional vector against N rows costs O(ND) for comparisons. Rebuilding all neighborhoods can cost O(N²D) before selection. T cached layers need O(Tn) coordinates per query plus adjacency. Worst-case repair visits the entire walk. |
| Other solvers | Measure connected-component changes, posterior recalculation, identification and downstream verification separately. A single shared factor or cohort edit can invalidate a whole study. No general local update bound follows from few changed rows. |

Use an independent exhaustive evaluator on small generated histories at
every prefix. Compare all fields, supports, old and new window memberships,
authorized progress, residuals and releases. Include permuted batches,
identical and conflicting retries, missing and corrupt pages, late updates,
grant changes, tenant collisions and simultaneous split or merge reversal.
Pause before and after each commit, activation, acknowledgement and release.
Revoke during ranking and inference, restart from a wider cache and try a
stale publication. Pair with hidden-only edits and require identical visible
transcripts. Zero unexplained mismatches, lost edits or stale effects.

Compare cold replay, overdelete/rederive and surviving-proof search, then
fresh versus layered walks. Scale history, arity, skew, density, churn,
permission splits, depth and fan-out beyond fixtures. Keep existing limits
and report refusals. Pair streams and hardware, alternate order and freeze
budgets before held-out runs. Report p50/p95/p99 cold and warm latency,
throughput, CPU, peak and steady RAM, lock waits, synchronization, queue
delay, transferred bytes, projection and index sizes, certificate bytes and
verification time. Break down insertion, correction, expiry, deletion,
revocation, recovery, work avoided and worst-case rebuild. Choose crossover
on development data. Compare local execution with distributed traces or Ray
only where measured saturation justifies transfer, barriers and recovery.

Require production-linked Verus obligations for checked arithmetic, head
selection, temporal membership, scope agreement and occurrence application.
Report proof scope separately from property tests, mutation and fuzz results,
BuildBuddy runs and integrated adversarial evidence. This document states
obligations and mathematical arguments only.
