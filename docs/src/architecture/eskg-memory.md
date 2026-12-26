# ESKG as tenant memory

**Reviewed design and release gates.** This document specifies a target and its release tests.
It makes no deployment or benchmark claim. The starting points are Galadril
`a2be7bb04`, [GOL 0.3.0](https://github.com/Aeluin-Technologies/GOL/tree/aebe92f9320ba064c392c303b94651576a4e4e52)
and [LI-ESKG](https://github.com/Aeluin-Technologies/LI-ESKG/tree/99571d2924f2a53bea10c78b09edab238535ff10).
The [v1 graph](eskg.md), [retrieval](library_retrieval.md) and
[certified knowledge](gol-knowledge.md) contracts remain binding through migration.

## Decision and alternatives

A tenant has one logical history. Store typed, revisioned assertions and their
role occurrences in PostgreSQL. Reuse an existing authoritative row through
an immutable reference when it already owns a payload. Index both directions
of incidence. Compute authorized subgraphs, transition matrices, factor graphs
and rule relations as disposable views of those references. An installation,
workspace, purpose or document collection can restrict a view without defining
a new entity namespace for each algorithm. A join across two contexts needs
explicit authority for both sides, the joining property, the operation and
its destination. Equal local keys across contexts establish no correspondence.

Let N be retained object and assertion revisions, I their role occurrences,
J direct lineage references and V the number of visibility classes. Exclude
payload bytes from the following comparison. These are bounds or cost drivers
to measure, without a presumed speedup.

| Design | Invariants and update cost | Limitation and decision |
| --- | --- | --- |
| Independent document, event and inference databases with bridges | Each local update is cheap. Coordinating copies costs at least one operation per affected store and recovery needs a cross-store cut. | A bridge can lag a retraction or revocation. Keep only as a migration comparator. |
| Binary property graph with pairwise expansion | A k-ary tuple costs up to k(k−1) directed links. | Projection loses role grouping without an assertion identifier. Counts and walks overcount large tuples. Reject as canonical storage. |
| Relation rows with named incidence | Space O(N+I+J) plus indexes. An append with k roles and j parents uses O((1+k+j) log(N+I+J)) tree work before joins and downstream updates. | Higher cost for traversal than packed adjacency. Select for atomic corrections, RLS, temporal reads and faithful role binding. |
| RDF named graphs or a native hypergraph store | Reification or incidence also achieves linear role storage. A separate authority must coordinate policy, ordering, recovery and certificates. | Reconsider if measured join or traversal costs dominate after indexing. Graph export needs a separately permitted effect. |
| Shared differential arrangements | Maintenance follows joined deltas and recursive rounds, with retained history until readers advance. Per-view state can approach V times the indexed facts. | Use signed changes and frontiers internally. Add a distributed engine only after replay equivalence and scope isolation, never as another writable history. |

A durable accelerator has a declared owner, key, revision frontier, rebuild
procedure, byte budget and eviction policy. Prefer an existing index with
the same operator and visibility semantics. A second embedding for a different
approved model is a distinct derived value. An algorithm name alone cannot
justify copying vectors or graph edges.

## Semantic model and storage

### Keys and types

The tenant comes from authenticated workload and delegation state. Object
identity is (tenant, opaque object ID). At import, map the full origin
(tenant, owner system, installation, workspace, source collection, local key)
injectively to an object. Preserve source generation and revision separately.
A passage occurrence includes document revision, extraction revision, ordinal
and source coordinates. Repeated text or equal pixels at different locations
retain separate citations. Assign stable IDs independently of global row
numbers, search rank and private insertion order.

The following are logical relations. All keys and foreign keys include tenant.
All references in an execution manifest resolve to immutable revisions.

| Relation | Required information and checks |
| --- | --- |
| Object | Stable ID, structural kind, origin and ownership. Kind is immutable. Documents, passages, media segments, observations, entities, states, events, latent identities, assertions, hypotheses, decisions, deductions and mechanisms have distinct kinds. |
| Assertion revision | Line ID, revision, expected predecessor, commit, operation, predicate pin, explicit polarity, epistemic type, temporal extent, production time, payload reference, evidence root and policy binding. One successor per predecessor and at most one revision per line per commit. |
| Incidence | Assertion revision, declared role, occurrence ordinal and target. The role declares stable identity or exact revision addressing. Bind identity lookups to an exact revision in the read manifest. Validate arity, role multiplicity, endpoint type, unit, direction, allowed repetition and order against the compiled contract. |
| Derivation | Output revision, procedure pin, input and control manifests, rule substitutions or model run, labels, applicable authority and custody receipt. Represent alternatives individually. Keep recursive logical supports distinct from execution ancestry. |
| Change | Tenant commit, ordinal, operation ID, affected keys, prior and new revisions and outbox state. Commit all effects of one change together. No gaps in an acknowledged consumer prefix. |

A business predicate pin contains the entire `GraphGolReference`, authenticated
GOLC identity, approved owner and deployment references. Use Registry's single
publication path and live installation checks. GOL defines nominal types,
role constraints, shape refinements, unit and time contracts, declared inputs,
rule meanings and effect obligations. Keep transport types outside the semantic
kernel. Structural metadata with no business classification retains its source
and policy. It cannot satisfy a typed premise until an approved mapping supplies
the exact binding. Reject missing or incompatible definitions. Do not silently
reinterpret a historical instance under a new generation.

For example, a transfer event with sender A, recipient B, asset X and observer
C is one tuple with four roles. A second transfer with the same participants
has its own occurrence. No association between B and C entails ownership.
A document can report the event, a camera can observe X and a rule can derive
a conclusion about it. Each of these has a separate source, epistemic type,
authorization path and correction lineage.

### Bitemporal cuts and corrections

Choose integer UTC Unix microseconds with POSIX leap-second semantics, explicit
timezone at ingestion and checked conversion. Reject a precision loss unless
the deployed mapping explicitly defines and records it. Use tagged instants,
half-open intervals [a,b) with a < b, and an explicit open end. An unknown
time matches only a request expressly admitting undated evidence. Store uncertain
bounds and their interpretation separately. A possible overlap cannot satisfy
a certain-time premise. Production time, phenomenon time and commit order are
independent. Eligibility for forecasting also requires availability by the
forecast origin.

Serialize the allocation of a positive tenant commit under a transactional
tenant head lock. Advance that head in the same commit as the rows and outbox.
A sequence allocated before commit without serialization cannot define a cut.
Store visible source watermarks for external immutable publications. A cut
requires an authenticated, causally closed vector of these pins. Wait within
a bounded deadline or reject an inconsistent cut. Keep raw counters internal.
Only the trusted ledger advances a tenant-wide frontier. A reader follows
a gapless projection of admitted changes with its own progress marker.
Advance this projection head atomically only on a visible change. Certify
completeness at a consistent snapshot using the projection's authorized
index or read the authoritative rows directly. A hidden change cannot require
waiting for a tenant-wide index, advancing a visible cursor or replaying a
hidden suffix. An unavailable projection needs a provisioned equivalent path
or the profile is ineligible for promotion.

At recording cut r, for each fully admitted line l choose the unique last
revision h(l,r) with commit ≤ r. Its transaction interval runs from its
commit to the next commit on that line, excluding the upper endpoint. Discard
tombstones. Then evaluate valid-time membership or intersection. At time v,
an instant t matches iff t = v. A period matches iff a ≤ v < b. Require s < e. A range [s,e)
intersects [a,b) iff a < e and s < b. Return the matching evidence with its
actual extent. For temporal recursion, evaluate each maximal interval of
constant input membership separately and each instantaneous boundary with
its incident point facts. A point inside a period participates
with that period only at the exact instant, never at an adjacent tick. Coalesce only equal values with equal provenance.
Never combine disjoint facts in one simultaneous rule body. Interval relations
such as precedes require an explicit typed predicate.

A replacement outside the requested period still suppresses its predecessor.
A partial correction atomically retires the old line and creates the explicitly
specified residual and replacement segments, preserving lineage. Validate
disjointness and coverage against the intended edit, including deliberate
gaps. Independent reports can overlap and contradict. A late observation
changes only subsequent recording cuts. A revocation changes access to all
cuts without adding a logical tombstone.

As a differential fixture, commit 1 records [0,10) and commit 2 replaces it
with [5,15). The answers for v = 3 at cuts 1 and 2 are present and absent.
At v = 10 they are absent and present. Add an independent negative report
on [8,12) at commit 3. Both signs hold at v = 9. Removing its last support
leaves positive support alone. Denying the required history instead prevents
the complete query.

### Write, delivery and recovery

1. Gateway authenticates tenant, actor, purpose, effect and immutable pins.
   Validate typed proposals, source spans, roles and transitive dependencies
   before accepting an operation. Scope idempotency by tenant, principal,
   installation, workspace, delegation, purpose, destination, operation and
   request ID. Replay only an identical canonical command and pins with renewed access. Reject reuse with a changed body.
2. Recheck live authority within the effect permit. Lock heads in a canonical
   order, compare expected revisions, validate target visibility, then append
   revisions, incidence, custody references, idempotency result and outbox
   atomically. Stage large immutable blobs privately first. Publish references
   only after digest verification. Reclaim failed staging outside the read path.
3. Consumers deduplicate by change key, apply each complete transaction and
   persist output plus frontier atomically. A gap requires authenticated replay.
   A crash after application and before acknowledgement causes an idempotent
   retry. Suppress stale completions by comparing all source, model and policy
   pins. Jobs have bounded queues, cancellation and scoped leases.
4. A read at r uses indexes complete through r with historical visibility, or a
   verified earlier checkpoint plus every change through r. Otherwise rebuild
   from the canonical cut under the same authorization or fail closed. No
   implicit fallback from a denied replay. Never advance a submitted query's
   cut to fit lagging data. Retention must preserve active pins and proof
   dependencies. Erasure renders dependent replay unavailable when evidence
   can no longer be reconstructed.

## Authority before computation

Define c as the authenticated tenant, actor, delegated workload, installation,
workspace, purpose, destination, operation, current policy snapshot and approved
program or model pins. A request specifies an allowed source universe U, cut r
and valid-time selector w. The trusted admission layer computes A(c,U,r,w).
It includes only complete authorized versions and the authorized facts needed
to establish visibility. It runs before candidate selection, counting, sampling,
statistics, blocking, normalization, graph construction, inference or ranking.

* Bind an authorized universe independently of hidden matches. Require
  explicit access to each selected collection, relation, endpoint, property,
  participation, source, derived value and its transitive dependencies.
  A relation missing a required participant is absent as a whole. Project a
  partial tuple only under a separately declared and authorized projection.
* Protect the existence of replacements and the fact of their absence. Admit
  complete line histories or a trusted current projection with approved
  disclosure semantics. Writers cannot silently narrow the visibility of a
  successor while leaving stale public data accessible. Require an authorized
  policy transition or reject the write. A complete deductive partition
  requires authority over its full declared domain and controls. If unavailable,
  deny the operation uniformly. Never drop denied premises to obtain unknown.
* Enforce tenant-scoped primary and foreign keys, RLS with both read and
  write checks, non-bypass application roles and transaction-local tenant
  context. The same boundary applies to vector, graph, blob, worker, outbox,
  model and cache state. Reset pooled state. A tenant boundary alone does not
  express property or instance permissions.
* Materialize authorized keys or execute in a verified equivalent isolated
  partition before SQL limits, degrees, graph expansion, IDF, ANN navigation,
  reranking and budget debits. Exact scans over the visible set are the reference.
  A globally trained private centroid, hidden ANN neighbor or shared learned
  prior can change results even when its ID never appears. Permit only public
  approved models or models whose complete training dependencies are admitted.
* Join GOL labels for all data and controls, including competitors, rejected
  alternatives, selected partitions, empty matches, stopping conditions, model
  configuration and prior state. Store authenticated manifests or factored
  pages with complete transitive coverage. Recheck access, purpose, destination,
  generation, dependencies and revocation epoch before every transfer, effect,
  replay and response. Fence the commit or release against concurrent revocation.
  Never reuse a previous receipt as a permission. Preserve the entire input
  manifest through release, even when the ranking eliminates all candidates.
  Recheck document and ontology selectors, discarded competitors and retained
  results. Abort the whole response on a change. Individual checks cannot
  linearize release. Require a common authorization snapshot and a final
  epoch-checked permit held through the irreversible effect, serialized with
  revocation by a shared read lease and exclusive policy changes. Apply this
  at every egress and commit. If any authority cannot enforce the fence,
  treat repeated checks as defense in depth and withhold qualification.
* Keep model workspaces request-local initially. Reuse requires equality of
  the full effective scope, visible data and history commitments, temporal
  coordinates, configuration, policy and pins, followed by live readmission.
  Invalidate descendants on policy change before serving. A new calculation
  has fresh lineage. Never relabel a denied computation.

**Noninterference obligation.** For two histories with equal authorized inputs,
control facts and public configuration at corresponding visible cuts, the same
query and random tape must give identical observable results. This includes
membership, order, scores, decisions, explanation, counts, pagination, status,
warnings, budget outcomes and visible updates. For randomized opaque receipts
require equal observable distributions and equal permitted decoded content.
Never expose global revision gaps, hidden digests, cache state or change counts.
Visible cursors bind the authorized projection and query. An invisible write
alone cannot expire them or consume visible change, result or iteration quotas.
Authority changes affecting the permitted projection are explicit inputs to
this comparison.

The argument is compositional. Equal admission yields equal canonical inputs.
Deterministic transformations with the same scoped resources preserve equality.
For updates, apply the same visible delta or an identity transition. A warm
cache must be observationally equivalent to recomputation. Test both histories
after each step, including hidden-only changes, overflow, pagination and restart.
Use isolated scheduling, reserved capacity, bounded admission work and protected
telemetry. Shared hardware latency, denial of service and traffic analysis need
separate threat-model review and measurement. This functional argument gives
no constant-time guarantee. Reserve logical bytes and admission slots per
independent visibility domain before use. Account for a shared immutable page
by its logical size in each reservation regardless of physical deduplication.
The [current shared evidence threshold](../../../services/gateway/KNOWLEDGE.md#capacity-of-the-shared-evidence-volume)
can change success after hidden writes. It cannot serve as this reservation.
Test admission with and without hidden writes across that threshold, including
an already stored identical page. Disable sensitive profiles if the deployment cannot
provide their required isolation.

## Four computations over the same admitted evidence

### Associative recall

Scribe supplies validated spans, typed extraction proposals, query vectors
and recognized facts under approved model profiles. Gateway binds each proposal
to an admitted occurrence. Use lexical and dense retrieval, query-to-fact
recognition and passage priors as separate seed channels. Deduplicate by
occurrence and provenance. Retain all distinct supporting passages. A recognized
phrase can nominate a node without asserting an identity. A similarity arc
requires a versioned compatible embedding space, metric, threshold and
direction. Deterministically break neighbor ties by scoped stable key.
A temporal query restricts eligibility before the first retrieval.

For channel j, let s_j ≥ 0 be its finite weights after the pinned rank or
similarity transformation. A channel is active exactly when its mass and approved coefficient
are both strictly positive. Normalize active channels by their own masses and
mix by their coefficients divided by the sum of active coefficients.
Validate the finiteness of every sum and every nonnegative coefficient. The resulting vector p sums to one. With no positive mass abstain.
Reject malformed, out-of-domain or nonfinite weights. Record coefficients,
transformations, cutoff, recognition and fallback policy in the manifest.

Build a sparse walk over participants and assertion nodes. For assertion e
and occurrence i with endpoint u, add weight a(e,i) to W[u,e] and b(e,i)
to W[e,u]. The role policy determines the permitted directions and nonnegative
weights. Account for repeated roles explicitly. Add approved semantic links
and passage membership in their own channels. Apply the same active-channel rule independently in each row.
Normalize over the eligible arcs of each active channel and renormalize
coefficients over just those channels at that vertex. A group of k roles
therefore shares its outgoing mass. Exclude forbidden arcs entirely. For a
vertex without mass set its transition row to p. This defines a row-stochastic
P with an implicit dangling-row operation.

For restart 0 < α ≤ 1 and x₀ = p, iterate

```text
xₜ₊₁ = α p + (1 − α) Pᵀ xₜ
δₜ   = ‖xₜ₊₁ − xₜ‖₁
```

Since a stochastic transpose has induced 1-norm one, the map contracts by
1 − α. There is a unique unit-mass fixed point. The error of xₜ is at most
δₜ / α in exact arithmetic. Include a verified upper bound on numerical error
in the residual before claiming a certified bound. Otherwise report a numerical
tolerance only. For raw passage scores a gap exceeding twice a valid bound
separates adjacent ranks. Use stable canonical summation, tie order and a pinned
floating-point profile. A two-hop participant transition passes through the
assertion. Specify path budgets in incidence steps. Return authorized citations
and contribution traces labelled as ranking evidence. If the iteration limit
is reached, abstain for a required exact contract or return a clearly marked
approximation when explicitly allowed. Keep dense-only fallback distinguishable
from a completed graph walk.

For n admitted vertices and m arcs a full iteration costs O(n+m) time and
O(n+m) resident storage. Exact dense scoring of d-dimensional vectors costs
O(nd) for n candidates. Avoid materializing the pairwise similarity matrix.
Use bounded streaming selection with measured candidate recall. A bounded
candidate walk is exact only within its declared induced view. Distinguish it
from the full authorized walk. For an edit, renormalize every affected row
and align x by scoped stable key, dropping deleted coordinates, giving new
nodes zero and normalizing surviving mass. Restart at p′ on a scope change,
empty surviving vector or uncertain correspondence. Update the residual αp′ + (1−α)P′ᵀx − x. A changed seed also changes
dangling rows. Resume only within a readmitted scope. Verify against the fresh
walk, including ties and budget status. Recompute if equivalence is uncertain.
A local edit can change the whole stationary distribution.

### Collective identity resolution

A batch is an explicit, immutable set of heterogeneous observations at one
admitted cut. Arrival order, queue timing and worker count cannot split a
connected inference problem. Determine candidate sets from authorized
prototypes, blocking keys, times and embeddings. Record blocking omissions,
thresholds and coverage separately. Geography can gate candidates without
being a probability model.

Observation i has assignment zᵢ in Cᵢ ∪ {newᵢ, noiseᵢ}. Cᵢ contains known
identities and explicit shared latent candidates. A private new state is
unique to i. Jointly new identities require shared proposed latent labels,
canonicalized by ordered observation membership to avoid counting permutations.
Require a bijection between feasible assignments and anchored partitions
including the distinguished noise set. Each unanchored singleton uses newᵢ
exclusively. Each new shared label must be used by exactly its proposed block
of size at least two or remain unused. Persisted latent identities have stable
anchors and may explain a single sighting. For two observations with no
anchors or noise and unit weights, the only partitions are separate and
together. The co-reference probability must be one half.
Noise never creates an entity. For a bounded exact partition oracle, enumerate
blocks once in order of their first member. A block can have at most one known
anchor. Enforce one-to-one linkage only for sources declaring that constraint.
Ordinary repeated observations of a single entity are allowed.

For approved parameters θ, lineage E and hard constraints H, define

```text
w(z) = 1[H(z)] · ∏ᵢ πᵢ(zᵢ) · ∏f ψf(z restricted to f, E_f, θ_f)
Z    = ∑z w(z)
P(z | E, θ, H) = w(z) / Z
```

Each factor declares its scope, data lineage, modality, calibration, likelihood
assumptions, units and model revision. Use unary evidence and multi-observation
factors for compatible tracks, co-occurrence and exclusion. Avoid counting an
extraction and its derived embedding as independent sightings. Require a joint
factor or explicit dependency model for correlated evidence. Include constraints
in the factor graph when deciding whether it is acyclic. Use checked log-domain
operations. Reject invalid support, zero normalizer and undefined values.
If the solver cannot express a required constraint exactly, use a qualified
constrained solver or abstain. A soft penalty cannot enforce a hard exclusion.

LI-ESKG owns candidate and factor representation, message passing and solver
diagnostics. Use exact sum-product on forests and enumeration or exact
elimination on bounded components. Cyclic loopy propagation is approximate
even after residual convergence. Record solver version, stopping reason,
iterations, damping, residual, boundary treatment and seed. Nonconvergence,
inconsistent support and uncalibrated slices require abstention from automatic
commit. Independent marginal maxima can violate constraints. Select a feasible
action a minimizing expected declared loss ∑z L(a,z)P(z), including review,
false merge, false split and noise costs. For additive per-observation losses,
optimize the marginal risk subject to joint feasibility. A pair loss requires
pair beliefs. Marginals alone cannot establish co-reference probability.
Resolve ties conservatively by review. Approve an irreversible identity change
only through separate authorized decision policy with its own evidence.

With factor arity k_f, table size D_f equal to the product of participating
domain sizes, variable degree dᵢ and domain size qᵢ, the pinned dense solver's
direct synchronous pass costs O(∑f k_f²D_f + ∑ᵢ dᵢ²qᵢ).
Tables and messages occupy O(∑f D_f + ∑ᵢ dᵢqᵢ) space apart from inputs
and diagnostics. Exact enumeration grows as ∏ᵢ qᵢ. Preflight checked products,
total bytes, iterations and component sizes. Report budget exhaustion separately
from low confidence.

Vision admits one complete component under a live permit with per-observation
payloads, unique tickets, exact result membership and a single candidate
snapshot. Use a pure atomic batch inference port. Return beliefs before any
policy decision or persistence. Require pair beliefs and log Z for exact
partition checks, or an explicit unsupported outcome for that profile.
The pinned adapter's marginal decisions and internal commit cannot implement
a joint feasibility policy. Add checked hard support in LI-ESKG or use bounded
feasible enumeration. Abstain outside the qualified fragment. Create each
chosen shared latent exactly once in the authorized decision transaction. Drain on cancellation before releasing the permit.
Persist candidate alternatives, normalized beliefs, factor sources, diagnostics,
decision and correction links through the tenant ledger. The native workspace
is recoverable computation state. Avoid a second independent durable commit.
Revalidate prototype versions and candidate completeness at commit. A stale
batch restarts from admission. On edits recompute the union of affected old
and new connected components, including splits, merges and observations that
could acquire a new candidate. Maintain reverse blocking dependencies including
empty lookups. A changed global calibration can invalidate every component.
Compare incremental results with deterministic cold solves.

### Deduction and alternative support

For each authorized partition and temporal slice, bind the finite dictionary,
signed base set B, program R and full source occurrence map. A signed atom is
a predicate, ordered typed arguments and a polarity. Both polarities participate
as ordinary positive atoms. Define

```text
F₀ = B
Fᵢ₊₁ = Fᵢ ∪ {head(g) | g is a typed grounding of R and body(g) ⊆ Fᵢ}
F* = first Fᵢ with Fᵢ₊₁ = Fᵢ
```

Monotonicity and a finite signed universe of size M give at most M strict
growth rounds. Return the membership pair for the positive and negative atoms.
The pairs 00, 10, 01 and 11 denote unknown, supported, refuted and conflicting.
No explosion or inference from failed access is allowed. Only explicitly
admitted evidence types may enter B. A hypothesis may be a premise of a rule
about hypotheses. A probability threshold cannot confer the observed type.

Maintain every base occurrence and every enabled (rule, substitution, premises,
head) as a support. Separate this potentially cyclic relation from an ordered
first-derivation witness. Check each fresh head against earlier premises and
independently check saturation over the complete program and input. Witness
soundness gives containment in F*. Saturation with B included gives the reverse
containment. A first derivation alone cannot certify unknown or complete
alternatives. A certificate binds the exact cut, selected partition, program,
dictionary, input digest and transitive custody through GOL and host receipts.
The logical certificate alone conveys no permission.

Apply signed occurrence deltas atomically. Remove a base atom only after its
last occurrence disappears. Overdelete the forward dependency closure of
lost premises, reseed surviving bases and unaffected facts, then rederive
through every incoming rule and propagate insertions to saturation. Refresh
enabled supports even when membership was unchanged. A cycle without a base
cannot support itself. Use GOL's verified revision path where its scope
preconditions hold. A dictionary or program change requires fresh certification.
Reauthorize all retained inputs and controls before reuse. Never translate
revocation into a negative delta.

### GOL P2 dependencies and rollout

Independent authority and scientific reviews accepted this amendment for
P2.1 in-memory work only. The proposed upstream contract
is `Aeluin-Technologies/GOL`, branch `feat/scalable-knowledge-p2`, document
`docs/scalable-knowledge.md`, sections 3–10. Replace the development
reference with a qualified immutable revision on adoption. The current
dependency remains pinned. Do not implement missing semantics in services.

GOL 0.3.0 pre-expands finite clauses. A binary transitive closure over n
members needs n²+n³ grounded rules, already 4,352 at n = 16. Use the existing
profile for fitting partitions. Require P2.1–2 and P2.4 for scalable dynamic
domains with an authenticated finite symbol dictionary, range-restricted
typed rule templates, indexed semi-naive joins and canonical substitutions.
Preserve repeated variables, constants, explicit polarity and source rule
occurrences. Require an independent exhaustive join checker over the final
relation for saturation and all enabled supports. Bind ordered pages,
cardinality, schema, boundaries and completeness to the trusted snapshot.
Verify no missing, duplicate or reordered pages. A self-reported digest
cannot establish completeness. Reject unsupported readers and excessive work.
Compare against eager grounding on their entire common fragment.

P2.3 provides a single nominal type graph and checked schema mappings.
An incidence key includes tenant, issuer, assertion, revision, declaring
relation and role, and ordinal. Keep original occurrence keys through
equality merges and splits. Reuse GOL instance and role validators.
During History v1 import, each assertion without a predecessor starts
a distinct line. Verify cut-by-cut equivalence before switching readers.
Cold-rebuild changed equality classes and all affected programs initially,
including rules whose constants change with unchanged base tuples. Refresh
canonical witness depths after a shortcut even if membership is unchanged.

P2.5 standard types distinguish media observations, passage anchors, named
participants, latent identity partitions and relation alternatives, joint
distributions, associative weights and causal mechanisms. Preserve model
support, calibration, lineage and intervention assumptions separately.
LI-ESKG, the walk engine and Amarth own their respective computations.
The first sparse fragment rejects mixing epistemic kinds even through
intermediate predicates. GOL checks later explicit projections. Apply
bounded temporal operators to signed literals with complete shifted
coverage. Exclude unknown time from certain-time inference.

The [Registry](../../../platform/registry/KNOWLEDGE.md) static link and
single schema digest, [Vision](../../../platform/vision/rust/GOL_PROJECTIONS.md)
direct parents and [Gateway](../../../services/gateway/KNOWLEDGE.md)
complete partitions and bounded contiguous history remain binding until
their replacements qualify. For P2.6, Registry validates the static GOLM
contracts and binds installations, capabilities, archive pins and the
complete contributor set in a separate deployment plan. Gateway admits
the plan, workspace, delegation, use sites, destinations and authority
version vector before reading any inputs. Vision may consume multi-producer
joins only through those typed, validated contracts. No ad hoc bridge,
implicit empty producer or effect cycle is admissible.

Authenticate the minimum profile independently of each artifact across
local, remote, cached and export paths. Require GOLC v3 for mixed projects
even on ordinary symbol reads. Refuse downgraded envelopes and v1 instances
requiring P2 even with the correct definition digest. Pin source versions
and segmentation before committing input pages, then the input root,
GOLE v2 semantic root and custody root in that order. Recheck all historical
dependencies and live permissions at release.

For G grounded rules and L body occurrences a counter worklist can saturate
in O(M+G+L) operations with direct indexing. Tree maps add logarithmic lookup.
Sparse execution avoids empty products but still pays for join intermediates,
enabled supports and rechecking. A dense closure can require cubic witness
storage. Bound and page that state. Partition recursion only with a proved
dependency decomposition or a global fixpoint across boundaries. Never certify
a locally closed fragment as a complete global result.

### Causal evidence

A mechanism revision names variables, units, lags, candidate parents, structural
assumptions, estimator, intervention semantics, identification status, uncertainty,
source window and procedure pins. Keep observed association, proposed structure,
identified estimand, estimate and simulated outcome distinct. No walk, identity
merge or Horn conclusion automatically creates a causal claim.

Amarth consumes an immutable authorized observation window with exact source
and feature mappings. Pin bucket origin, sampling interval, missingness,
timestamps, identity policy and cutoff. Its existing closed [s,e] observation
contract needs an explicit adapter using s ≤ t ≤ e for point observations.
Do not add an unchecked tick to e. Specify deduplication at adjacent closed
boundaries. Preserve existing scientific windows and report late or empty
slices. Reject post-cut observations, future corrections and unapproved
features. Pass uncertain identity through declared alternatives with joint
weights when available, otherwise abstain or run a separately labelled
sensitivity analysis. Recheck the retained causal receipt on use. Estimator
redesign and automatic interventions are outside this migration.

## Interfaces and implementation order

The domain owns line transitions, temporal selection, support semantics and
validated scoped identifiers. Rust application ports take admitted snapshots,
bounded work limits and cancellation. Storage, model calls and transports are
adapters. Composition roots alone choose implementations. Enforce dependency
direction with crate boundaries or dependency tests. GOL owns semantic checks
and their versioned wire contracts. LI-ESKG owns statistical computation.
Gateway owns admission, effect permits and custody. Neither library depends
on Galadril services. Registry owns the published definitions and approved
profiles. Keep tenant policy outside the libraries.

Expose versioned operations through existing authenticated transports and SDKs.
Callers supply logical selectors, expected revisions, time selectors, query
parameters and opaque continuation handles. Resolve tenant, active generation,
storage keys, allowed purpose and model choices on the host. Require bounded
values and reject unknown variants, mismatched pins and invalid timestamps.
Keep domain results as a discriminated union.

| Operation | Success | Other outcomes |
| --- | --- | --- |
| Append, replace, split or retract | Scoped immutable receipt and committed revision | Conflict, invalid contract or unavailable authority |
| Read or explain at a cut | Typed occurrences, exact source spans, temporal scope and permitted lineage | Expired cut, unavailable scope or incomplete history |
| Recall | Ranked occurrences with engine, approximation status and permitted citations | Abstention, exhausted budget or unavailable scope |
| Resolve | Versioned hypotheses, diagnostics and separately authorized decision status | Review, unsupported component or stale batch |
| Prove, revise or replay | Four-valued result with independently checkable proof and private custody handle | No logical answer on failed verification or admission |
| Export observation window | Admitted immutable feature and relationship manifest | Empty eligible window or rejected transfer |

Map internal failure causes to a uniform external unavailability response
where distinctions could disclose protected data. Authorization failure cannot
trigger a less restricted mode. Bind cursors to the same admitted view and
ordering, expire on relevant scope changes and reauthorize on every page.
Studio should display evidence time, recording perspective, confidence,
conflict, approximation and source separately. Clear protected state and
cancel pending requests on context changes. Pengolo must preserve document
revision, coordinate, access revocation and deletion through retrieval.
Scribe can propose extractions and recognition, with no independent authority
to publish identities or conclusions.

| Stage | Deliverable | Gate before promotion |
| --- | --- | --- |
| 0 | Freeze audit, design, baseline revisions, workloads and resource envelopes. | Independent review of semantics, permissions, migration and statistical protocol before structural changes. Record dispositions. |
| 1 | Characterize legacy paths. Establish preauthorized read sets, exact scoped retrieval and paired hidden-history tests. | No observable differences under hidden mutations. Exercise real RLS, pooled connections, live revocation and cross-service rechecks. |
| 2 | GOL contract fixtures, Registry publication, Rust temporal and incidence kernels, transactional history, outbox, reference adapter and versioned SDK reads. | Verify temporal laws, atomicity, digest fidelity, restart and backfill reconciliation. Reject stale readers. |
| 3 | Native sparse walk over the admitted view, Scribe recognition, Gateway ranking, Pengolo citations and Studio explanations. | Differentiate full and bounded walks. Compare pinned upstream and dense baselines. Confirm no redundant production graph or index. |
| 4 | LI-ESKG batch contract, Vision collective factors, durable hypotheses and incremental corrections. | Enumerated posterior and decision oracles, admission races, calibration and component replay. |
| 5 | Certify temporal assertions, alternative supports and sparse GOL joins where required. Connect Amarth window receipts. | Independent replay, full versus incremental equality, Verus obligations, current scientific assertions on both engines. |
| 6 | Exercise all consumers and SDKs in the deployed stack. Backfill, shadow and switch by approved installation. | Quality, safety, cost, recovery and independent review gates on exact revisions. Retire superseded writers, readers, storage and dependencies after rollback rehearsal. |

Run GOL P2.0 review alongside stage 0. Stages 1–5 may characterize current
contracts and prepare failing fixtures in parallel. Gate new stage 2
instances on P2.2–3, stage 3 and 4 scientific projections on P2.5 and
cross-producer operations on P2.6. Stage 5 needs P2.1–5 for temporal
maintenance. Activate only capabilities released through P2.7 with an
immutable dependency update, signed commits and independent review.
Exercise `//platform/registry:gol_linkage_test`,
`//platform/vision/rust:gol_composition_test`, `//services/gateway:gateway_test`,
`//tests/e2e:knowledge_lifecycle_test`, SDK compatibility and the full
`bazel test //...` suite on BuildBuddy exclusively, including CI. Archive
the tested revision, feature matrix, proof output and invocation evidence.

### Migration and rollback

Inventory each source of truth, ACL, generation, ID mapping and consumer.
Start change capture at a consistent source snapshot before idempotent
backfill. Preserve the original precision and nullability. If transaction
history is missing, mark the earliest known cut and reject earlier queries.
Never invent evidence times or auto-promote a text match. Quarantine unresolved
references, missing lineage, conflicting keys and unknown permission mappings.
Reconcile counts, ordered commitments, role incidence, source spans, labels,
proofs and withdrawals at the same frontier. Replay concurrent changes before
cutover. Require zero unexplained differences.

Run shadow reads through the same admission path. Keep outputs private.
Keep one authoritative writer for each object throughout the switch. Fence
old writers at an atomic routing epoch and drain or revalidate in-flight
effects. Before admitting new-only constructs, verify lossless reverse replay
or retain a compatible reader of the new history. Roll back by fencing writes,
restoring the last qualified reader and replaying through the current frontier.
Recheck stage 1 protections on the rollback reader. If reversibility or policy equivalence fails, remain read-only or unavailable.
Never restore stale grants or discard new writes. Retire a legacy path only
after dependency scans, replay, retention checks, recovery rehearsal and
consumer qualification. Keep pinned external comparators isolated from serving.

### Independent review dispositions

The authority review requires scope-local progress and storage reservations,
linearization of each release, unique heads at a commit, explicit treatment of
instants, context-bound replay and a rollback that retains every admission gate.
Stage 1 includes hidden-history pairs at the scan and storage limits, revoking
an omitted candidate or selector during inference and varying private custody
metadata without affecting retrieval or the public projection. Require the
source receipt and live field permissions independently of event visibility.

The scientific review requires canonical latent blocks, a pure solve before
joint decision, active-channel normalization and a finite walk oracle. Follow
the [audit](eskg-research.md) for the distinction between upstream parity and
quality comparisons. These requirements are design decisions. Their executable
tests, proofs and deployment evidence remain release gates.

## Verification and scientific acceptance

### Safety and equivalence

Write a failing behavioral test before each change. Generate bounded histories
including adjacent intervals, simultaneous corrections, contradictory reports,
duplicated evidence, cyclic supports, tenant collisions, changed grants,
permuted input, delayed events and retries. Shrink counterexamples and retain
reproducible seeds. Compare every prefix against an independent cold reference.
For small domains exhaustively enumerate assignments and support sets.
For rational inputs solve (I − (1−α)Pᵀ)x = αp independently over rationals.
A truncated Neumann sum of terms 0 through h has omitted mass (1−α)^(h+1).
Enumerate only bounded paths, including zero-weight channels and cycles.
Inject crashes on both sides of each commit, frontier update and release.
Exercise denied and unavailable authority, mixed-tenant pools, stale worker
tickets, revoked cached answers, index lag and cancellation under load.
A hidden high-degree hub, duplicate passage, more hidden rows than the retrieval
cap and a hidden high-scoring rival must leave every allowed observation
unchanged. Include the empty authorized universe.

Use Verus on production Rust predicates for interval membership, head selection,
checked products, scope agreement and change application. State induction
obligations for prefix replay, monotone closure, supported deletion, eligibility
before normalization and noninterference under composition. Bind each theorem
to its production implementation, assumptions and executable tests. Report
mathematical proofs, machine-checked obligations, bounded exploration, numerical
checks and end-to-end experiments separately. Explicitly track trust in policy
services, database isolation, clocks, serialization, model providers and
floating-point code. A proof of an integer guard cannot qualify a distributed
execution.

### Study design

Freeze a manifest before opening held-out results. Pin dataset license, digest,
split, preprocessing, source and model revisions, prompts, token and candidate
budgets, policy, seed, hardware, software, concurrency and cache state. Preserve
official partitions and report exclusions. Split identities and conversations
as groups, use rolling temporal origins and fit calibration on training or
validation only. Keep injected corrections and unanswerable controls out of
training. Use the same admitted evidence, generator and resource envelope for
matched comparisons. Publish separately any official configuration that differs.
Report unsupported tasks explicitly.

| Question | Comparators and workloads | Measures |
| --- | --- | --- |
| Associative retrieval and long memory | Current Galadril, lexical, dense, hybrid, pinned upstream HippoRAG 2, native walk and ablations of recognition, passage seeds, semantic and temporal links. Use official HippoRAG tasks including MuSiQue and 2WikiMultiHopQA, and LongMemEval S and M. | Recall@k, joint supporting-evidence recall, nDCG, MRR, citation precision, QA accuracy by category, abstention precision and recall, indexing and query cost. Separate retrieval from answer generation. |
| Temporal reasoning | Graphiti, DyG-RAG, TG-RAG and version-blind controls on common supported data. Use timestamped histories, late edits, conflicting sources and ECT-QA where licensed. Compare GraphRAG separately on global questions. | As-of accuracy, interval and ordering accuracy, update stability, stale-answer rate, retained-history recall and edit latency. |
| Collective identity | Current single-observation Vision, independent assignment, constrained matching, collective model and exact small partition oracle. Include repeated subjects, missing modalities, distractors, unseen identities and noisy tracks. | Candidate recall, pair and B³ precision/recall/F1, false merge/split cost, log loss, Brier score, calibration by slice and risk versus coverage. |
| Multimodal evidence | Licensed synchronized text, images, audio and video with spans, cross-modal identities and adjudicated event windows. Include real long-video tasks such as M3-Bench, controlled replays and a binary expansion ablation. Compare HyperTSRAG on a matched available implementation or identify the comparison as a reproduction. | Cross-modal grounding, event and participant accuracy, temporal localization, attribution, modality dropout, hallucinated support and end-to-end resource cost. |
| Inference and corrections | Cold least fixpoint, GOL eager evaluator where supported, incremental engine and independently checked replay. Include chains, diamonds, cycles, replacements and last-support deletions. | Per-sign precision and recall, four-state confusion matrix, support-set equality, proof acceptance and rejection, affected size, time to consistency and retained bytes. |
| Amarth compatibility | Existing scientific scenarios, identical Local and Ray workloads, fixed windows, restart and tenant asymmetry. | Exact input membership, source and receipt agreement, expected rows and scientific assertions, queueing, late data and explicit failure counts. |

Use paired per-question or per-component differences with cluster bootstrap
95% intervals at the independent conversation, identity group or source level.
Predeclare primary metrics, minimum relevant effects, noninferiority margins,
sample-size rationale and multiplicity correction before evaluation. Measure
resource use across independent repetitions with warm and cold caches, isolated
and concurrent tenants, increasing graph size, skew and update rates. Report
p50/p95/p99, throughput, queue delay, CPU/GPU time, peak and steady RSS,
allocations, index and history bytes, bytes transferred and cost per question
and edit. Count timeouts and abstentions in denominators. Compare retained
quality at matched coverage. Report raw paired samples with protected evidence
removed. A kernel benchmark cannot establish end-to-end improvement.

Require zero observed authorization violations, invalid accepted proofs,
unexplained exact mismatches, lost committed updates or silent downgrades.
These are vetoes independent of mean quality. Require predeclared confidence
bounds and service budgets to pass for each promoted profile. Until margins,
budgets, datasets and results are recorded, scientific acceptance remains open.
Record signed commits, independent review findings, GitHub Actions runs,
BuildBuddy invocations, exact source identity, executed versus cached targets,
coverage and engineering gates. Run Bazel builds and tests exclusively through
BuildBuddy, including the complete workspace suite. Treat missing evidence,
unavailable comparators and failed gates as explicit qualification gaps.
