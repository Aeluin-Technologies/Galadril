# Scientific interfaces and admission

Draft 2 after architecture, security and proof review. This is a coordination contract, with no wire,
registry or deployment authority. It extends the existing
[ESKG design](../src/architecture/eskg-memory.md) and
[knowledge protocol](../src/architecture/gol-knowledge.md). The component
specifications must supply independent realizations, rejection tests and
costs. A host may omit an unsupported capability only by rejecting a request
requiring it before reading data.

## Owners and common values

| Authority | Accepts | Emits | Does not decide |
| --- | --- | --- | --- |
| GOL | Typed declarations, complete admitted inputs, explicit premises | Schemas, executable contracts, checked derivations and proof obligations | Live permissions, search rank, estimator choice |
| ESKG | Scoped immutable references, assertions, corrections, evidence | Versioned knowledge, view cuts, influence graph, ranked references | Posterior calibration or interventional validity |
| LI-ESKG | Observation occurrences, scoped providers, factors, joint constraints | Revised hypotheses over partitions, states and uncertain relations, proposed decisions, receipts | Physical identity by fiat or causal structure |
| Amarth | Study definition, measurements, optional coherent identity draws, assumptions | Candidate graph classes, identification or obstruction, estimates, plans and diagnostics | Identity promotion or authorization |
| Host | Verified artifacts and live requests | Policy-filtered cuts, durable effects, revocation fences and audit receipts | Alternative semantics for rejected language features |

Implement the following logical records with the existing validated types
where they exist. All identifiers are opaque in their issuer namespace.
A local integer, external subject string, feature hash, or equal embedding
cannot unify two occurrences.

* Ref = (tenant, issuer, kind, stable key, immutable revision). The issuer
  injectively binds owner system, installation, workspace and collection.
  Cross-issuer reuse of local key 7 creates distinct occurrences. A revision
  names exactly one canonical payload and security obligation set. A changed
  assertion gets a successor. Split and merge name predecessor sets. Reject
  conflicting reuse. An observation occurrence survives relinking.
* Definition = (tenant, owner, namespace, ontology ID and version, symbol
  kind and key, exact source revision, generation and deployment, archive
  digest, profile, required capabilities, verification evidence). Compare
  against a separately trusted minimum profile. Retain all fields of
  GraphGolReference at the existing GraphQL boundary.
  Content addressing only identifies bytes. Verify the trusted issuer,
  installation, scope and current approval separately. Unknown kinds,
  missing capabilities or unresolvable links stop the request.
* Time = (phenomenon interval, record interval, time basis, precision,
  uncertainty). Use half-open intervals on ordered clocks, explicit open
  ends and a distinct unknown. Point events carry an instant. Select on both
  axes. Select the revision head at the recording cut before checking
  phenomenon time. Replacing [1,5) by [7,9) removes the claim at 2 in
  the later cut. Derive a record end from its successor without editing
  history. Preserve closed-end selectors as tagged points with explicit
  adjacent-window ownership. Never add a tick at a maximum instant.
  A late observation changes a later record cut. It must leave the
  previous as-known cut reproducible under current authority. Never order
  independent clocks by their serialized spelling.
* Assertion = (Ref, Definition, signed predicate, ordered typed role
  occurrences, typed values, Time, assumptions, competing claims, supports).
  Preserve role and argument ordinals, occurrence multiplicities and original
  terms even after equality rewriting. Distinguish evidence for and against.
  Neither, either and both are legal
  logical states, separate from incomplete inputs or refusal to answer.
  A passage, image region or audio interval names a source revision, selector,
  coordinates, transform and captured time. Large bytes stay with the owner.
* Run = (private scope, operation and version, input manifest, dependency
  generations, deterministic configuration and randomness, resource class,
  output kind, diagnostics, receipts). A query projection uses only
  authorized content for public identifiers, ties, clocks and commitments.
  Global sequence gaps, private tokens, inaccessible counts and cache hits
  never appear in the visible transcript.

Output kinds are disjoint. They include observation, statement, deduction,
identity or relation posterior, decision, retrieval signal, causal candidate,
identified functional, interval bound, estimate, simulated outcome,
experimental proposal and abstention. Each includes its own units, scale,
meaning, conditions, uncertainty and provenance. PPR is conserved walk mass
under a specified restart policy. BM25 is a lexical score. A posterior names
a random variable and conditioning model. None licenses a new equality,
deduction or intervention. Any conversion is a new typed operation with
fresh evidence and independently checked preconditions.

## Dependency and correction protocol

An influence edge (input revision, consumer revision, kind, site, group)
points in the direction of change. For logical support only, group binds
ordered AND premises within one justification. Distinct groups record OR
alternatives. A competing rank input or population choice is never optional
by analogy with a proof alternative. Keep every
influence on actual computation, including reducing, ordering, negative
membership and program choice, even when a shorter proof suffices.
Use both immutable incoming references and rebuildable reverse postings.
Record relation and selector versions, including authorized empty sets,
so newly matching rows can invalidate a result that had no old edge.

| Kind | Cycle and correction semantics |
| --- | --- |
| Logical | Positive recursion closes at a finite least fixed point for the admitted fragment. A cycle cannot support itself. Recheck all alternatives after loss of a root. |
| Probabilistic | Factor cycles are model structure. Record exact or approximate solver, convergence status, declared residual, order and evidence roots. Recompute affected components, including newly joined ones. |
| Causal | Keep endpoint marks, lag and assumptions. A simultaneous system needs a specified solution and intervention semantics. Recheck identification before estimation. |
| Associative | Walks allow returns. Changes of degree, normalization, vocabulary and seed selection can affect the whole projection. Revalidate against deterministic cold replay. |
| Provenance | Revision lineage and run ancestry are well-founded. Represent mutually recursive claims inside one certified result with separate logical edges. Never mint new roots for derived copies. |
| Execution | Schedule checked port dependencies and effects. Reject unsafe cycles. Mutual symbol references or causal loops provide no runtime ordering. |

For a correction, stage one atomic change set at the expected predecessor
cut, including simultaneous line retirements and residual lines after
a split. Across services use an authenticated causally closed vector.
Collect reverse reachability in the old graph plus changed selector and
membership postings in both cuts. Revalidate before new contributions.
Consolidate insertions and deletions by occurrence. Evaluate affected
components under the appropriate semantics, compare complete outputs,
including explanations and effective obligations, and propagate changes to
a fixed point. Bound iterations and refuse unresolved results. Exclude new
opaque receipts, timestamps and run IDs from convergence. Allocate custody
records once at acceptance. Invalidation alone cannot schedule an effect.
An algorithm with no proved smaller dependency region invalidates the
whole affected projection. Rebuild on missing indexes or incompatible
versions. Commit revisions, reverse postings, invalidations and publication
intent atomically within the owner or with a replayable commit record.
Serve only a coherent generation. Readers refuse stale intermediates.
Retry by scoped operation key and payload digest. A lost acknowledgement
leaves an unknown outcome until reconciled with the effect owner. Never
infer rollback from a timeout. Tombstones and issuance high-water marks
survive compaction and recovery.

## Probabilistic coupling

Let U = (Z,S) be a partition and hidden states, V = (G,θ) a causal structure
and its mechanism parameters. X and Y are declared views of admitted roots O.
For the following simple factorization, assume disjoint likelihood contributions
and a proper conditional model. Shared covariates are conditioned upon,
with every stochastic observation contribution counted once. More general
overlap requires an explicit joint likelihood with measurement errors and
selection. A directed dependency is insufficient to establish independence.

Write q(u) = p(u|X), h(v|u) = p(v|u,X) and L(Y|u,v) = p(Y|u,v,X).
The shorthand suppresses X on the right-hand modules. Dropping dependence
on X in an implementation needs separate conditional independence assumptions.
With an auxiliary copy v′, use

$$
m_\eta(u) = \int h(v'|u)L(Y|u,v')^\eta\,dv',\qquad
\pi_\eta(u,v) =
\frac{q(u)m_\eta(u)}{\int q(w)m_\eta(w)\,dw}
\frac{h(v|u)L(Y|u,v)}{m_1(u)}.
$$

Set m₀ = 1 explicitly. Require finite positive normalization at every
required conditional and common support for the selected mode. A zero
conditional under the cut calls for a model conflict report. Do not silently
remove an inconvenient partition and renormalize.

* Default cut (η = 0) forwards coherent partition and state draws, with
  their weights, approximation error and invalidation roots. Changing Y
  leaves the law of U unchanged. Independent pairwise marginals cannot
  stand in for transitive partition draws.
* Semi-modular (0 < η < 1) requires a registered influence parameter,
  prior and auxiliary model, sensitivity grid, separate tuning data and
  an explicit feedback permit. Powering a fitted posterior downstream is
  a different target.
* Joint (η = 1) reduces to the ordinary joint posterior for the stated
  factorization. It requires a jointly reviewed finite model and solver
  or documented approximation, a common root manifest and one coupled
  evaluation. There is no unlimited message loop.

Follow [Carmona and Nicholls](https://proceedings.mlr.press/v108/carmona20a.html)
for directed tempering and [Liu and Goudie](https://arxiv.org/abs/2211.03274)
for modular decompositions. [Linkage for causal inference](https://arxiv.org/abs/2002.09119)
illustrates why plug-in links can hide uncertainty. These models do not
establish causal identification. Require compatible populations, treatment
versions, estimands, units and identification across all weighted draws.
Report unresolved mass and sensitivity or bounds when they differ.
For a common estimand, pool conditional means and both within- and
between-draw variance. Separate Monte Carlo error from model uncertainty.

Reject any path that feeds a conclusion derived from an identity hypothesis
back as fresh independent evidence for that hypothesis. Track root lineage
through embeddings, predictions, imputed links, replays and transformed
features. For example, an image supports Z, Z selects a study cohort and
the estimated effect generates a label for that same image. A fresh label
identifier does not make the evidence independent. Cut mode rejects the
feedback edge. Coupled modes integrate the original roots once inside
the declared model. A genuinely new blinded measurement can initiate a
successor evaluation with an updated manifest and a new authorization cut.

## Non-interference and release

For principal p, complete context c and operation o, let A(p,c,o,H) include
the entire permitted projection and effective decisions on the requested
operation and permitted data, aligned at externally specified steps of
history H. Exclude internal denials, private epochs, invalidations, scan
counts, queue activity and cache state from A. Adding a denied edge must
leave the antecedent true. Let T be the externally visible transcript,
including refusal categories, returned rows and scores, order, pages,
effects, externally observable identifiers and diagnostics. Require

$$
 A(p,c,o,H) = A(p,c,o,H') \implies
 T(H,q,k,r) = T(H',q,k,r)
$$

for fixed query q, approved configuration k and random tape r. Couple
r by stable visible keys and stage, never by global arrival order.
Define the policy-relative property also for a second tenant changing
arbitrarily. Authorize the requested universe before opening a candidate
index, taking samples, selecting a model, computing corpus statistics,
pruning edges or building an inference context. Every stage must factor
through A. Deterministic composition then preserves equality by induction.
The statement is an obligation on actual host behavior. Wall time,
shared resource contention, queue denial and external timing channels
need independent isolation tests and explicit operating assumptions.
Do not expose a timeout or partial result driven by hidden candidate counts.
Fix per-scope queue capacity and guaranteed service opportunities independent
of inaccessible workloads. If admission, eviction or a retry changes the
observable outcome, the profile fails even if raw timing is out of scope.
Opaque continuations require authenticated scope, visible-view commitment
and authorized position. Revalidate every page. For randomized opaque
envelopes compare under coupled test randomness, or establish equality of
distributions for identical permitted content. Never erase deterministic
differences by masking output fields.

A scoped admission binds tenant, principal, delegations, context, workspace,
owner, purpose, destinations, effect permits, policy and data revisions,
model, compiler and complete input manifests. A restricted projection is
explicitly selected. Missing mandatory partitions abort without revealing
which item was absent. Live authorization precedes derivation, transfer and
release. Include controls, prior revisions, intermediate selectors and
discarded alternatives in GOL flow joins. Reuse an immutable definition
only after validating its binding. A cache entry cannot grant live access.
Prohibit shared learned graph neighborhoods, IDF, ANN quantizers, seeds,
warm posterior state or PPR residuals influenced by denied inputs.

Retain RLS, SpiceDB, applicable Cedar checks, Gateway permits and GOL IFC.
Follow the [Zanzibar consistency model](https://www.usenix.org/conference/atc19/presentation/pang)
and verify [SpiceDB consistency choices](https://authzed.com/docs/spicedb/concepts/consistency).
A minimum revision token alone does not serialize an effect with revocation.
Use a release gate ordered with all relevant authority mutations. Stage
privately, validate the full obligation set at the gate and atomically
linearize transfer or discard. Each stream chunk or independent effect
requires a new gate. If any authority cannot participate or supply an
equivalent fenced decision, the strong profile cannot be enabled. An older
authorized disclosure cannot be retrospectively erased.

## Acceptance vectors

1. Replay identical visible histories with hidden documents, hidden hubs,
   inaccessible links, a different protected cluster and arbitrary foreign
   tenants. Exercise paired raw histories through admission before testing
   the kernels. Match transcript bytes, including truncation and empty
   pages. Repeat cold, warm, evicted, interrupted and with foreign queues
   full. Identical authorized arrays alone exercise only determinism.
2. Pause after admission, while ranking, during inference, at handoff and
   during restart. Revoke a discarded contributor. No new release after
   the revocation linearizes. Check both serial orders at a racing gate.
3. Retract one source of a diamond, then the last source of a cycle.
   Compare signs, depths and enabled supports to a cold current-cut run.
   Compare history, custody and permissible release to independent replay
   of the same operations. After revoking a previous alternative, historical
   reuse may be denied even when a fresh evaluation can proceed. Insert
   a first match into a formerly empty relation.
4. Force a lost acknowledgement and replay duplicate and conflicting
   requests. Reuse no issued identifier, including after merge reversal.
5. Under a two-partition finite model vary Y alone. Cut marginals on U
   stay equal. Test intermediate η against auxiliary enumeration and η = 1
   against direct joint normalization. Use binary U,V, uniform q and h,
   and likelihood rows (1, 1/4) and (1/4, 1/4) for a fixed Y. The mass
   on U=0 must be 1/2, 3/5 and 5/7 for η=0, 1/2 and 1 respectively.
   In each run P(V=0|U=0) stays 4/5. Duplicate one root under a new ID.
6. Exchange an orientation-ambiguous PAG and a suspected latent common
   cause. Preserve endpoint marks, family, lag, uncertainty and assumptions
   under round trip. Reject any implicit orientation, edge deletion or
   cycle breaking for estimation. Refuse an unsupported intervention,
   and never materialize the latent as a person.
7. Hold reference labels and test-fold transformations outside every engine.
   Keep the workload, environment, code pins, cold/warm distributions,
   refusal counts, memory and verification costs with the result.

No release or migration follows from this draft. Promote a capability
only after independent reviews, differential and adversarial evidence,
a compatible reader and tested restoration of the previous generation.
