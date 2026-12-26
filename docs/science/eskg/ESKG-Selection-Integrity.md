# ESKG v2 · Selection integrity

Proposed amendment to [retrieval](ESKG-Retrieval.md),
[admission](ESKG-Security.md) and [maintenance](ESKG-Incremental-Reasoning.md).
It specifies which contributions may determine **what reaches a reader**.
The host supplies live decisions under GOL contracts. Evidence authenticity,
semantic validation, selection rights and permission to execute a downstream
effect are separate checks. No bound here establishes answer correctness.

## Evidence and scope

The [submission history](https://arxiv.org/abs/2606.12290) records two
versions. Read their full texts separately. Fei et al.
[v1, 10 June 2026, §§IV–V](https://arxiv.org/html/2606.12290v1) analyze
structure that changes retrieval without appearing among the citations
and recompute on authenticated structure. Their
[v2, 24 November 2026, §V and Appendix A](https://arxiv.org/html/2606.12290v2)
allows another writer's contributions through that writer's own records,
also changing how restart credit travels and which passages count in the
entity restart denominator. Its coupling argument requires agreement on transitions conditional
on staying outside those records. The abstract landing page alone does
not describe this revision adequately. Neither the reported measurements
nor the paper's selector assumptions establish a Galadril guarantee.
The definitions, bounds and qualification plan below specialize our walk.

## Two cuts and one authority boundary

Fix a principal, workload and delegation, tenant, installation, workspace,
purpose, operation, destination, policy, approved producer set, temporal
cut, query, retrieval profile and coupled random tape. Let A(H) be the
authorized projection history of the security contract. Let S(H) be the
canonical history of inputs permitted to influence **this selection**, built
inside A. Include permitted decisions on use and release and any authorized
refusal state. Exclude global epochs, unrelated readable material, internal
denials and scan counts. [Site authority](ESKG-Selection-Authority.md)
specifies the binding. See the [version comparison](research/ESKG-Selection.md)
for empirical scope. The writer may be perfectly authenticated and allowed to publish
a report without being allowed to redirect another installation's ranking.

* **Confidentiality.** Equal A requires equal externally visible transcripts
  under either profile. Hidden writes never enter either calculation, even
  to estimate sensitivity. No influence allowance applies to denied data.
* **Strict selection, the default.** Equal S requires equal entire selection
  transcripts even if readable material outside S changes. Include scores,
  ordering, errors, abstention, context, citations, explanation, pagination,
  processor transfers, budget outcomes and permitted effect inputs. Only
  the operation being compared is fixed. A separate direct read can return
  that material if authorized. Any eligible candidate can displace another
  one, so even eligibility requires a selection grant.
* **Collaborative selection, explicit opt-in.** Admit an additional,
  enumerated set of contributions with defined recipients, sites and
  budgets. Equal expanded S still requires equal transcripts. A change to
  admitted collaborative structure may alter scores. A quantitative budget
  applies only to its declared observable and comparator. If the operation
  requires invariant context or decisions, require strict selection or
  independently check that stronger property before release.

To build S, bind each contribution to a verified originating principal,
producer and installation, immutable source occurrences, transformation
and control dependencies, precise output site and live permission. A site
can select an eligible record, score a seed, add a directed occurrence,
alter a weight, resolve an identity, govern expiry, choose a partition or
set a tie or stopping rule. Keep the asserted tuple and its ranking uses
distinct. Require all participants and controls individually admitted.
A service extracting a mention inherits the source responsibilities.
A system-generated identifier, copied report, signature or shared endpoint
confers no endorsement. A missing attribution fails validation. Treat a
malformed write outside S at its own boundary without changing the reader's
result. If required authority or completeness for S cannot be established,
refuse uniformly. Distinguish such a failure from the successful exclusion
of an optional, ineligible contribution.

Build all in-scope counts, statistics, indexes, seed frequencies, recognition
inputs, neighborhoods, memberships, channel activations, row sums and
candidate lists from S before selection. This applies to temporal validity,
deduplication, summaries, model choice, reranking and context packing too.
Use only admissible model dependencies or approved public artifacts.
A disallowed contradiction cannot expire an earlier fact. A correction
of another line requires the line owner's authorized transition. For
independently supported structure recompute the surviving contributions
from S. Never retain a previously aggregated weight from a larger universe.
If the transformation cannot be decomposed, require the entire authorized
derivation or rebuild independently under an approved mapping.

Use operation-specific frontiers and progress. Do not expose a digest of
excluded writes, debit their work to the reader or invalidate a reader's
cursor because of them. Isolate queues, caches and releases as in the
security contract. A deterministic stage using only equal S, public
configuration and its coupled tape produces equal state and emissions.
Induct over stages and handoffs, treating excluded writes as identity steps.
This is a sufficient argument conditional on actual enforcement, including
the scheduler and external processors. It does not prove those assumptions.

### Shared bridges and cross-plugin joins

Suppose an authorized specimen passage from plugin A and a calibration
passage from plugin B each mention instrument I. Keep both passage Refs,
their two mention sites and the independent instrument binding. Reading
both passages does not grant A permission to attach B to I. A link from
a shared concept to a passage changes that concept's outgoing distribution,
even if it came from the owner of the passage.

1. In a strict search confined to A, B does not enter the graph, term
   statistics, candidate budget or seed denominator. A separate B-only
   search can show B. Combining the lists is itself a new selection.
2. A joint projection requires explicit opt-in by the consuming operation
   and verified endorsement from the authorities governing every affected
   producer and target. Pin the approved GOL mapping, import and deployment
   closure, compatible instrument identity contract, participating ports,
   exact contributions or bounded derivation rule, directions, temporal
   scope, channels, purpose, recipients, limits and expiry. Reject implicit
   transitive trust. A→B and B→C do not license A→C. A text match, posterior
   or bare permission to write a plugin cannot authorize a join.
3. In the endorsed view, two independently admitted mention paths can bridge
   the passages. Keep each occurrence, including repeated text, distinct.
   A joint derivation depends on both contributors. A new report referring
   to B cannot rewrite B's mention count, source attribution or validity.
   If a bridge becomes ineligible, remove it before normalization and
   recompute. Preserve any other independently eligible path. Refuse an
   explicitly required join if its contract is unavailable.
4. Track lost and newly enabled memberships, including empty selectors,
   direction changes and endorsement expiry. Invalidate affected scores,
   contexts, receipts and pending effects. Recheck all dependencies at each
   irreversible handoff under the revocation fence. Historical permission
   cannot authorize a new transfer.

## What a structural change can do

Let R be a fixed set of eligible passage occurrences. Scores s and s′
are compared in descending order with a fixed stable tie key. For old
top-k set K, a membership change occurs exactly when some j outside K
outranks some i inside K in the new order. With Δ = s′−s this requires
Δⱼ−Δᵢ ≥ sᵢ−sⱼ, with equality decided by the key. If the minimum boundary
gap g is positive and every coordinate moves by at most b, then g > 2b
suffices for stability. An upper bound exceeding the gap predicts no
particular change. Check internal adjacent boundaries for ordered results.
Changing eligibility, source caps or the candidate pool requires a separate
check. An absent record cannot be treated as an eligible score of zero.

**Authentic output, changed selection.** In a finite reference walk start
at concept s with transitions to two absorbing, authentic passages a,b
in proportions 3/5 and 2/5. With restart α and β = 1−α, their stationary
scores are 3β/5 and 2β/5. Interchanging the proportions interchanges the
winner for 0 < α < 1 without changing either passage. Checking only the
winner's origin accepts both answers. The strict view excludes unendorsed
weight changes. No rejection of the passages themselves is needed.

**Incidence alone is insufficient.** With equal active channel coefficients,
let one row have channel 1 pointing only at a and channel 2 only at b.
Add a contributor's own passage c to channel 1 with the same weight as a.
The row moves from (1/2,1/2,0) to (1/4,1/2,1/4). Conditional on avoiding
c, the old ratio 1:1 becomes 1:2. Thus the outside-step premise of the
own-records coupling need not hold here. This example invalidates that
proof transfer, without disproving its conclusion under its stated premises.
Likewise an arbitrarily small positive weight activating an otherwise empty
channel can receive half a row. A cap on unnormalized weight or link count
alone cannot bound the resulting normalized share by that cap.

## Quantifying admitted collaborative influence

The following is an ESKG bound for stationary walk mass. Compare two
**authorized** evaluations. Use the same α in (0,1], metric and coordinate
meaning. Align vertices by stable scoped occurrence on the union of both
views. For absent vertices use zero seed and no incoming transition from
present vertices, completing absent rows by a fixed stochastic convention
such as self-loops. This preserves the active solution. Treat a changed
meaning as removal plus addition. Both evaluations need valid positive
seed mass. No-seed abstention is a separate outcome.

Write p,p′ for seeds and P,P′ for the full stochastic rows **including**
each walk's own dangling replacement. Let π,π′ be the stationary column
distributions. Define TV(x,y) = ‖x−y‖₁/2, e = TV(p′,p) and
dᵤ = TV(P′[u],P[u]). Then

```text
π′−π = α(p′−p) + β(P′−P)ᵀπ + βP′ᵀ(π′−π)
TV(π′,π) ≤ B = min(1, e + (β/α) Σᵤ πᵤ dᵤ).
```

Indeed the last transpose has induced norm one in the vector
1-norm. Apply the triangle inequality to the row expansion and move
β TV(π′,π) to the left. The reverse comparison with π′ gives another
valid bound. Each coordinate and every fixed subset mass moves by at
most B because the signed difference sums to zero. If all rows dangle,
π = p and π′ = p′. Omitting both the seed change and the implicit rows
would incorrectly predict zero influence. Never divide by observed passage
mass or renormalize passages and retain the same certificate.

**Bounded policy.** Pin the reference projection and an accountable group
of installations or contributors before evaluation. For coalition C,
compare to the view with its optional contributions absent and all resulting
controls recomputed, holding the others fixed. Omit dependent joins as a
whole unless a separate independent derivation survives. Define a per-group
seed allowance ε and normalized row allowances δᵤ in [0,1]. Check e ≤ ε
and every dᵤ ≤ δᵤ after all normalizations. This gives a conservative
a priori bound min(1, ε + β maxᵤ δᵤ / α). A tighter bound can use verified
baseline masses. For a normalized approximation x with TV(x,π) ≤ h,
Σᵤ πᵤ dᵤ ≤ Σᵤ xᵤ dᵤ + h because each dᵤ lies in [0,1]. Use outward
error bounds for all arithmetic. A floating residual alone is empirical.

One constructive profile mixes complete normalized proposals with a
fixed baseline. For each row allocate fixed nonnegative shares λᵤⱼ
summing to at most one. Give the remainder to the baseline. An inactive
share returns to that same baseline. Apply the same construction separately
to seeds. For two versions differing only in proposal slots J, row TV is
at most Σⱼ∈J λᵤⱼ by convexity. Charge every slot depending on C, including
shared derivations, to the affected set. This argument requires unchanged
other proposals and baseline. Include changes to dangling replacements
in the checked rows. Rerunning native active-channel normalization after
mixing voids the construction. Use a distinct approved profile for this
operator or check final rows directly under the native profile.

Pool aliases, replicas and jointly controlled installations. Require an
aggregate comparison to a fixed endorsed base in addition to individual
caps. Two individually small changes can jointly cross a boundary. Many
small revisions can drift arbitrarily far if every step resets the baseline.
Rebase only by a separately authorized decision. A bound relative to
absence is not automatically a bound between arbitrary contributor versions.
Use the triangle inequality through a common reference or compare directly.
If baseline access, coalition coverage, seed validity or a required bound
is unavailable, withhold that collaborative result. No silent mode change.

For finite outputs x,x′ with certified 1-norm errors E,E′ to π,π′,
respectively, coordinate displacement is bounded by B + E + E′.
Use the first passing iterate from t = 0 as specified by retrieval.
For a tiny rational oracle solve both systems independently. A score bound
does not certify stopping flags, fusion, ties, explanations, reader behavior
or actions. Verify the exact protected transcript where required. Keep the
reference and budget diagnostics within the same disclosure boundary.

## Paired qualification

Freeze before held-out evaluation the issuer and contributor groups, grants,
allowed sites, query histories, record cuts, selectors, legitimate bridge
labels, seeds, metrics, k, pinned α, numeric error policy, coalition limits,
acceptance margins and resource budgets. Keep all labels out of the engines.
Use synthetic effects with no external action. Preserve separate unchanged
upstream HippoRAG 2, hosted Scribe and native arms under the
[retrieval protocol](ESKG-Retrieval.md). Compare an independently rebuilt
strict view, an own-records comparator under its actual restart assumptions,
and the endorsed collaborative profile. Keep post-selection provenance
checking as an offline negative control.

| Pair from raw history | Expected comparison |
| --- | --- |
| Denied relation, hidden tenant, changed private identity, foreign queue pressure or broad cache warmup | Identical A and S. Compare all released bytes, costs visible as status, side effects and internal admitted arrays. |
| Readable record with no selection right, unendorsed weight, duplicate attribution or proposed expiry | A may differ. Strict S and the selection transcript stay identical. Verify that an independently permitted direct read still works. |
| Authorized bridge alone, then two writers sharing a passage or concept | Recover legitimate paths against a cold endorsed oracle. Record both directions, support retention and unintended loss from over-filtering. |
| Endorsed changes individually, together and over a revision sequence | Compare every prefix to its pinned baseline and cold replay. Check seed, row, coalition and stationary bounds, rank ties, displaced winners and first excluded item. |
| Revoke one required contributor during normalization, context construction or release, then restore a checkpoint | Refuse stale effects. Compare to replay of the same rights history. Preserve unaffected independently authorized evidence. |

On pairs with successful lists K,K′ at the same k, report membership change
1[K ≠ K′], ordered change, lost slots |K minus K′|/k for full lists and
the rate of membership changes with no changed contributor's content in
either context. Define the latter denominator as all successful paired lists
and separately report the conditional rate among changed lists. Record
short lists, refusals, coverage, stale releases, failures and status changes
over **all** attempts. Count an endorsement violation even if rank is stable.
Measure maximum and distribution of e, dᵤ, actual TV, bound slack and
certified gap coverage. Report baseline-correct to changed-wrong transitions
over baseline-correct cases, with abstentions separate. Pair these with
gold-support Recall@k, joint bridge recovery, source fidelity and false
suppression of legitimate joins. Separate beneficial, harmful and neutral
authorized changes. No blanket zero-change target for collaboration.

Resample paired independent history or source clusters with the registered
retrieval protocol. Report confidence intervals, repeated-query dependence,
cold and warm latency, CPU, peak memory, index size and verification costs.
A full sparse comparison of materialized aligned rows costs O(n+m) given
destination-sorted, coalesced rows or indexed scratch accumulation. Sum
repeated destinations before TV or overlap. Sorting by evidence key alone
does not suffice. Use implicit dangling rows with cached seed TV for two
dangling rows. For one dangling and one sparse row, sum the overlapping
probability via seed lookups. Each independent cold reference adds its own
projection and O((T+1)(n+m)) walk work before verification. Exhaustive
coalitions can require 2^g evaluations for g groups. Predeclare a bounded
family or prove a uniform cap. Never extrapolate sampled coalition results
to all subsets. Any hidden influence, unendorsed selection, stale release
or violated certified bound vetoes qualification regardless of mean recall.
