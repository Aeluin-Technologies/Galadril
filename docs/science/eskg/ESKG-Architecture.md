# ESKG v2 architecture

Draft 2.0, revision 1. This is the implementation contract for the
[tenant memory design](../../src/architecture/eskg-memory.md). The
[source audit](../../src/architecture/eskg-research.md) and
[v1 contract](../../src/architecture/eskg.md) define the migration baseline.
The proposed Rust kernels have no runtime authority. Integration must
demonstrate the [release conditions](ESKG-Security.md) separately.

## Authority and data movement

Maintain one logical tenant history. PostgreSQL owns assertion lines,
typed incidence, changes and custody references. When an existing domain
already owns a revision, register its immutable address and verified
manifest. Keep raw documents, passage bodies, vectors, frames, scientific
arrays and dense simulation traces at their respective owners. Ingest a
collection revision and indexed selectors for large populations. Resolve
individual occurrences on demand. An explicit assertion about a member
binds its exact address. AGE edges, retrieval indexes, factor graphs and
proof partitions are reproducible projections with no independent writes.

| Boundary | Authoritative input | Result consumed by ESKG |
| --- | --- | --- |
| Registry and GOL | Approved package, pinned import closure, verified GOLC, live installation | Typed predicate and role validation, rules, effects, IFC obligations and independently verified proof records |
| Gateway and storage | Authenticated actor, workload, selected universe, read or effect permission | Complete authorized cut, serialized commits, fenced handoffs and custody |
| ESKG | [Revision records](ESKG-Data-Model.md) and admitted changes | Typed occurrences, competing statements, projection generations and invalidations |
| LI-ESKG | Observation occurrences, providers, factors, constraints and root lineage | Joint identity and state alternatives, probabilistic relations, diagnostics and decision proposals |
| Amarth | Study, immutable window, identity alternatives, assumptions | Structures, identification or obstruction, estimates and simulation receipts |
| Scribe and clients | Permitted evidence and operation profile | Extraction proposals or presentation of the released projection |

Use the [Registry lifecycle](../../src/architecture/gol-registry.md) with
its sole manifest and deployment pins. ESKG consumes an admitted binding
through a port. It cannot compile an alternate definition or upgrade a
historical reference. GOL verifies semantics, while Gateway establishes
partition completeness, current access and effects. The independent
libraries do not import host services or each other through ESKG.

## Versioned port contract

Each request binds contract major 2, accepted minor, operation, required
capabilities, scoped operation key, normalized command, exact definition
and profile pins, expected cut or heads, resource bounds and cancellation.
The host supplies verified scope privately. Reject unknown variants,
unrecognized mandatory capabilities and incompatible readers before
opening data. A minor extension must preserve the previous decoded meaning.
A change to equality, time, obligations, rank arithmetic or replay requires
an explicit compatible profile or a new major and migration.

Use validated Rust newtypes and closed enums. Canonical equality compares
typed records in schema order, with tagged options, exact integer units,
ordered sequences and maps sorted by canonical key. Reject duplicate keys,
nonfinite numbers, lossy conversions and ambiguous encodings. Bind the
approved codec and digest version before durable exchange. Compare the
canonical command on retry. Do not equate implementations by type names
or accept unverified bytes. The deployed GOL codec remains authoritative
for GOL values.

| Application port | Input → success | Required refusal |
| --- | --- | --- |
| AdmitCut | Scope, partition, record cut, time selector → complete authorized snapshot with dependencies | Expired, inconsistent or unavailable cut |
| ValidateTuple | Exact binding, ordered roles, targets, values → typed revision proposal | Mismatched definition, capability, target or unit |
| PlanEdit | Expected heads, complete edit → validated change batch with before and after images | Conflict, invalid lineage or coverage |
| CommitBatch | Admitted batch and effect permit → immutable receipt | Stale authority or head, uncertain outcome on lost acknowledgement |
| Maintain | Previous frontier and complete delta → affected selectors, runs and replacement postings | Gap, conflicting duplicate, stale generation or rebuild required |
| Recall | Admitted snapshot, query, pinned profile → ranked occurrences and typed signals | Reject invalid inputs. Abstain on no seed or exhausted tolerance search unless explicitly authorized to return a marked approximation for exhaustion |
| VerifyResult | Run, complete inputs, scientific payload and custody → checked typed result | Unresolved obligations or unsupported inference |
| Release | Staged result, full influence manifest and destination → fenced effect receipt | Changed authority, expired obligations or unknown settlement |

Internal errors preserve cause. External responses follow the security
contract. Operations borrow immutable input slices and own staged output.
Bound bytes, incidences, work, queued batches and deadlines before allocation.
Poll cancellation between bounded units. Stop producing new effects on
cancellation. Reconcile any effect already submitted.

## Commit, project and recover

1. Stage payloads privately and check their digests. Resolve exact bindings,
   selectors and external dependency pins. Check closure of the source
   vector. Independent source counters cannot be compared as one clock.
2. Within the release fence lock the tenant head and affected line heads
   in stable order. Compare all expected versions, validate complete edits,
   and allocate the next positive private commit transactionally. Append
   revisions, incidence, influences, reverse postings or durable invalidation
   intent, custody, idempotency outcome, head and outbox atomically.
3. Scope retry by tenant, principal, workload and delegation, installation,
   workspace, purpose, destination, operation and request ID. A changed
   command conflicts. Reauthorize an identical retry before disclosing the
   original outcome. Resolve an unknown commit with the owning journal.
4. Consumers apply whole authorized batches in order. Persist derived
   segments, membership subscriptions, reverse references and frontier
   together or publish one verified manifest by compare-and-swap. Stage
   replacements off-path. Compare input, definition, policy and model
   generations again at publication. Reject late completions.
5. On a gap authenticate replay from a complete checkpoint or rebuild
   the affected projection at the requested cut. No mixed generations.
   Retain active pins, tombstones, issuance watermarks and proof ancestors.
   Erased required evidence makes dependent replay unavailable.

Each accelerator declares its owner, scope, revision frontier, byte ceiling,
eviction, rebuild source and deterministic comparator. Start with admitted
lexical postings, exact vector segments, temporal ranges and directed
occurrences. A query opens one coherent generation. Compute seeds and
walk from scratch until maintained query state passes cold equivalence.
Track empty selectors, rejected competitors, normalization and expiry.
A new eligible document can change an old ranking without touching any
previous winner.

## Scientific boundaries

Keep six typed influences from input to consumer. Logical cycles use GOL's
rooted finite semantics. Probabilistic loops use solver diagnostics. Causal
cycles require declared dynamics or simultaneous solution semantics.
Associative returns are legal. Production ancestry is well-founded.
Execution requires an ordered plan or separately supervised rounds.
A revision of an observation reaches each through distinct sites.

Compare semantic outputs, witnesses and effective obligations for
convergence. Exclude fresh run IDs, receipts and processing timestamps
from this comparison. Keep phenomenon and availability times. Bound
rounds and refuse unresolved results. Allocate custody once at acceptance.
Invalidation alone grants no permission to schedule an effect.

Use the common scientific contract's default cut. Pass coherent weighted
draws of identity and state (Z,S) forward to Amarth for (G,θ). Keep the
study population, treatment versions and estimand comparable across draws.
Report unresolved mass when identification differs. Preserve selection
and shared-source dependence through every transformation. Reject the
path observation → identity → cohort → effect → fresh identity evidence.
Semi-modular feedback requires an explicit permit, registered auxiliary
likelihood, influence parameter and sensitivity study. Joint inference
requires one reviewed generative model accounting for each root once.
Record unsupported modes as refusals. ESKG stores the run and its
dependencies without implementing either statistical solver.

## First cross-package fixture

D1 supplies a complete snapshot carrying a private scope, profile, cut,
visible frontier, ordered revisions and selector versions, plus an atomic
change carrying the same scope, expected and successor frontiers, batch
key and ordered before/after pairs. D2 returns a candidate generation
with scoped keys, exact inputs, typed influences, subscriptions and ranked
output. D3 consumes the previous influence set and the change, then returns
invalidated keys and required owner operations at the successor frontier.
The host invokes D2 and atomically installs its generation and D3's
postings. No component receives a database connection through this API.

Use two installations that both issue local key 7. Only the first is
admitted. At frontier A an observation is valid on [1,5). An empty
[7,9) subscription and a nonempty [1,5) subscription both depend on it
through membership. A replacement moves validity to [7,9) at B. Require
two dirty selectors and no contribution from the old observation to
[1,5). At B a replay of A's completion cannot publish. Repeating the
change leaves the same index and frontier. Altering the second installation
must change none of these admitted results. Test admission from raw
histories separately from the already-admitted kernel records.
