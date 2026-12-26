# Amarth graph model

Draft 1 · logical profile `amarth.graph/1` · proposed native contract.
[Architecture](Amarth-Architecture.md) defines admission and revision handling.
A checked graph has a well-defined interpretation under a named model family.
Structural validity says nothing about whether those assumptions hold in the study.

## One immutable revision

- Graph carries a scoped Ref, predecessor set, study and projection revisions,
  family and restrictions, explicit vertex set including isolates, canonical
  edges, mechanism bindings, design, assumptions, competing models, evidence
  roots, query-specific identification requirements and validation receipt.
  Distinguish supplied hypothesis, discovery candidate, derived projection
  and invalidated revision. No state transition rewrites evidence.
- A vertex key binds a variable Definition, unit or relational perspective,
  scale and tick if applicable. The variable declares domain (finite levels,
  ordered, count, real or typed vector), valid range, physical unit, clock,
  eligibility, measurement mapping, observation status and intervention
  domain. Model selection indicators, masks, context, measured proxies,
  hypothetical hidden states and disturbances separately. A mask value
  cannot substitute for a substantive level. Role in a contrast belongs to
  the query. A hidden common cause has no authority to name an ESKG entity.
- An edge binds two keys and marks **at** those keys, a kind, lag with time
  basis, rule or supplied premise, evidence, uncertainty type and revision.
  Canonical storage orders fully resolved endpoint keys and permutes marks
  with them. A lagged template also retains the role of the earlier variable.
  Reject self-pairs on one occurrence, duplicates, unknown vertices, stale
  premises, nonfinite weights and conflicting encodings. Keep parallel kinds
  only where expressly allowed. Unknown adjacency, tested absence,
  forbidden edge and untested pair have different search records.
- Mechanism binds a versioned equation or kernel, ordered typed parents and
  offsets, exogenous inputs with joint law or independence constraints,
  domain, parameter revision and uncertainty, invariant environments and
  intervention semantics. Observed graph structure alone needs no fitted
  mechanism. Executable SCMs require total bindings, compatible parent lists,
  well-defined noise and support, and a declared solution for each admitted
  intervention. Replacing an equation retains unaffected mechanisms.
- Premises carry scope, source, status, challengers and expiry. Keep design
  evidence, logical proofs, sampling error, model ambiguity and numerical
  tolerances distinct. A receipt binds validator revision, exact inputs,
  checks attempted, work exhausted, witnesses and dependent premises.
  A verifier reconstructs these checks independently of producer flags.

## Legal interpretations

| Family | Admitted structure and meaning |
| --- | --- |
| DAG | Tail to head only. Verify a topological order covers every vertex and edge. Hidden nodes remain explicit until a specified projection. |
| ADMG for identification | Directed edges form a DAG. Bidirected edges denote possible shared latent influence. Keep both A → B and A ↔ B when present. No undirected edges or selection conditioning in the first ID profile. Do not impose ancestral maximality. |
| MAG | Simple directed, bidirected or undirected graph. No directed cycle. A head at A excludes directed ancestry from A to the opposite endpoint. No head may touch an endpoint incident to an undirected edge. Every nonadjacent pair must have an m-separator. |
| CPDAG | Exact summary of one DAG Markov equivalence class. Directed edges are compelled. Undirected edges encode reversible orientations with joint constraints. |
| PAG | For one MAG equivalence class, preserve invariant tails and heads and use circles for varying endpoints. Preserve class restrictions jointly. Selection-capable MAG tails can reflect ancestry of selection. A directed MAG edge may hide confounding. |
| Restricted or incomplete | Preserve background-constrained subclasses, temporal and relational classes, RFCI outputs, conflicts and truncated searches as distinct tagged results. A circle in a checked PAG is different from unfinished computation. |

Use [ancestral graph semantics](https://www.cmu.edu/dietrich/philosophy/docs/spirtes/annals2002.pdf).
For disjoint X, Y, C, a path connects given C when each interior collider
(two incident heads on that path) is in the directed ancestor closure of C,
including C, and every interior noncollider lies outside C. Absence of such
a path gives m-separation, or d-separation for DAGs. For a finite reference
checker enumerate simple paths with edge kinds, including alternative bows.
Check maximality by finding one separating subset of the remaining vertices
per missing pair. A witness of connection records ordered edges. A separation
requires a complete check, never a failed path search.

For a DAG with hidden variables and no selection, its ID projection retains
directed paths with hidden interiors and bidirected paths with heads at both
observed ends and only hidden noncolliders inside. Keep supporting paths and
the original model restrictions. Under selection, instead compare conditional
independences among observed variables given the fixed inclusion variables
in the source DAG. For a small ancestral projection connect pairs lacking
any observed separating subset under this conditioning. Mark a tail where
the endpoint is an ancestor of the other endpoint or of selection, otherwise
a head. Verify the resulting MAG and separation signature. Selection on
X → D ← Y can give X — Y. Marginalizing X ← H → Y alone gives X ↔ Y.
Either pair in isolation can yield the same observed dependence. Changes
of inclusion rule, row-specific masks or incomplete sampling frames require
their own design model. No automatic recovery of a population effect follows.

## Whole-class check

For p vertices and m adjacencies, enumerate **all** assignments on that
skeleton before comparing proposed marks. Allow two directions per DAG
edge and up to four MAG edge types. Filter by family validity. Group by the
vector of separation answers for each pair and each subset of the other
vertices, or by skeleton and unshielded colliders for DAGs. For MAGs, a
qualified replacement must also handle
[colliders with order](https://arxiv.org/abs/0908.3605).
Compute each whole group's invariant marks, compare exactly and retain its
class identity. Apply extra design restrictions inside a named class and
label the resulting subset separately. Do not prefilter by the candidate's
claimed arrows. Nonempty extension alone accepts the incorrect two-node
unrestricted PAG A → B, whose canonical form is A ○—○ B.

Budget up to 2^m or 4^m assignments and p(p−1)2^(p−2)/2 binary queries
per assignment for p ≥ 2, multiplied by separation costs. Even one naive
path search can be factorial. Bound signatures, path visits, allocations,
certificate bytes and verifier work separately. DAG validation takes
O(p+m) time and space. MAG ancestry by repeated reachability costs
O(p(p+m)) before maximality. Saturating work estimates reject oversized
jobs before allocation. An incomplete check yields unchecked status,
with no class-based identification. A valid class still needs a functional
valid across its admissible models for the requested query.

## Time, feedback and relations

A dynamic SCM defines initial history, innovation dependence, transition
kernels, regime schedule, cadence and finite horizon. Expand an offset ℓ
as X[t−ℓ] to Y[t], ℓ ≥ 0. Check chronology through hidden variables,
same-tick order, history availability, cross-unit exposure and regime
boundaries. Retain all lags including positive self-history. Repeated
templates with p variables and m edges over T ticks take O(T(p+m))
explicit storage plus history. Stationarity is an assumption. Do not
derive a static DAG from feedback across time.

A separate cyclic profile admits simultaneous blocks only with a
checkable solution law for baseline and every requested intervention.
For example, for x = Bx + u on real coordinates, an exact bound on the
maximum absolute row sum below one yields contraction in the sup norm.
Hard clamps leave a principal submatrix with the same bound. Check the
remaining system and finite residual, report error at most residual divided
by one minus the bound in that norm. A singular or unsupported system
abstains. This certificate licenses the specified equilibrium calculation.
DAG discovery and ID remain disabled for simultaneous cycles.

A relational template binds schema revision, entity and relationship
classes, roles and cardinalities, legal paths, terminal attribute,
perspective, path semantics, skeleton revision and grounding rules. Retain
shared ground occurrences, path intersections and canonical dependency
supports. A directed dependency targets a base attribute from a path in
that perspective. Validate schema constraints and acyclicity assumptions
before using [RelFCI](Amarth-Discovery.md). Acyclicity on one sampled
ground graph cannot certify every allowed grounding.

## Required rejection vectors

In the MAG profile reject A → B → C ↔ A for ancestry and A — B ← C
for incidence. Accept the first graph as an ADMG in the ID profile.
Reject the MAG X ↔ A ↔ B ↔ Y with A → Y and B → X. The inducing
path leaves X and Y inseparable despite the missing edge. Preserve an
ADMG bow through serialization. Reject a future observed parent routed
through a hidden intermediate, an invalid intervention on an unresolved
coordinate, and conflicting mirrored marks. Exhaustively compare small
classes under variable permutations. Failure, cancellation or loss of
authority produces no repaired graph.
