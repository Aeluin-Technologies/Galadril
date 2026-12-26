# ESKG v2 · Associative retrieval

Proposed deterministic reference and qualification contract. It extends
the [memory walk](../../src/architecture/eskg-memory.md#associative-recall)
and [comparison protocol](../../../benchmarks/ESKG.md). It makes no claim
of numerical parity, quality gain or production readiness.

Apply [selection integrity](ESKG-Selection-Integrity.md) and
[site authority](ESKG-Selection-Authority.md) before constructing the
operation's snapshot. A readable passage without a selection grant must
not consume a slot, even at zero mass. Structural uses need their own
approval independent of the cited record.

## Admission and observables

Given authenticated scope c, admitted universe U, recording cut r, temporal
selector w and query q, the host first obtains the complete authorized
projection A(c,U,r,w) under the [knowledge semantics](ESKG-Theory.md).
Bind delegation, installation, tenant, workspace, purpose, operation,
destination, effect permits, policy, source and model pins. Missing mandatory
coverage aborts uniformly. A separately declared restricted view can omit
entire unauthorized tuples. Never prune required roles individually.

Before limits, statistics, recognition or selection, isolate admitted rows,
edges, controls, extraction models and learned representations. Compute
document frequencies, degrees and neighborhoods there. An index built over
a superset can alter traversal, quantization or truncation. Exact scans of A
are the oracle. Approximate indexes require approved training and construction
dependencies, deterministic build order from A and an explicit approximation
profile. An equal final set alone cannot justify reusing an insertion-sensitive
graph. Prohibit sharing hidden summaries, IDF, ANN centroids, walk residuals,
prompts, budget counters or model state. This applies within one tenant too.

Fix a versioned profile k and random tape ρ keyed to visible stage and stable
occurrence. For histories H,H′ with identical A and admissible controls at
each externally specified step, require

```text
Transcript(H,q,k,ρ) = Transcript(H′,q,k,ρ)
```

As agreed with the [security profile](ESKG-Security.md), exclude internal
denials, private policy epochs, scan counts, cache state and queue activity
from A. A denied edge must leave the antecedent true.
Include result bytes, order, scores, citations, explanation, page tokens,
errors, abstention, truncation, fallback, notifications and released effects.
Given equal admission, a canonical deterministic stage reading only A and
equal earlier outputs gives equal outputs. Induct over stages and pages.
Cache reuse must refine this cold behavior. Couple receipt randomness too.
A hidden mutation is a stuttering step, consuming no visible quota, clock,
seed draw or cursor lifetime. This argument assumes isolated scheduling and
deterministic providers. An exposed timeout driven by hidden load violates
the contract. Measure resource contention and timing separately. Reject a
strict profile lacking the required isolation or reproducibility.

Enforce PostgreSQL RLS, SpiceDB, applicable Cedar checks, GOL flow joins and
Gateway permits at their owning boundaries. Keep full data and control
dependencies, including empty selections, discarded rivals and external
model inputs. Reauthorize at derivation, reuse and each transfer, response
or stream chunk. The host must serialize release with all relevant revocations
and discard the entire stale computation on a failed fence. Removing a
competitor at release leaves its influence intact. An old receipt cannot
grant access. No strong release profile without a common fence.

## Canonical pipeline

Pin extraction, tokenizer, recognized-fact model, approved spaces and metrics,
temporal policy, eligible kinds, channel weights, transformations, cutoffs,
direction, tie keys, restart, solver, numeric environment, iteration limit,
error criterion, candidate policy, fusion, reranker, reader and context budget.
Reject missing required settings. Use deterministic reduction order by
scoped canonical occurrence keys, finite checked arithmetic and a pinned
serialization including zero handling. Record private run and custody manifests
separately from disclosable explanations.

1. Retain episodic evidence as passage or media occurrences. Separate mention,
   concept descriptor, entity, observation, event and assertion vertices.
   A consolidated semantic claim links all its supports and opponents.
   A lexical bridge permits association without identity. Repeated text
   at different coordinates remains independently citable. Deduplicate
   repeated delivery by occurrence and extraction provenance only.
2. Form channels over eligible vertices. The exact lexical control uses
   distinct query terms and sums over matched terms the quantity
   log(1 + (N − df + 0.5)/(df + 0.5)) × tf × (k₁+1) /
   (tf + k₁(1−b+b length/meanLength)). N counts admitted passages,
   df counts passages containing the term, tf counts its tokens, k₁ > 0
   and 0 ≤ b ≤ 1. No matching terms gives no hit. For an empty or entirely
   zero-length corpus return no lexical hits without division. Compare dense
   vectors only under compatible model, dimension, roles and metric. Reject
   zero norms for cosine and nonfinite scores. Keep query-to-fact recognition,
   passage priors, time and modality signals separate. Require recognized
   IDs to resolve to offered facts. Preserve raw scores and units.
3. Per channel j sort hits by the prescribed metric direction and stable
   key, apply its declared cap and transform to nonnegative finite sⱼ.
   A reference transform uses 1/(c₀ + rank), c₀ > 0, one-based ranks and
   zero for absence. A lower distance can therefore receive greater mass.
   Given nonnegative finite λⱼ, activate exactly those with positive
   coefficient and positive sum Sⱼ. Define
   p = Σ active λⱼ sⱼ/Sⱼ divided by Σ active λⱼ. Reject invalid totals.
   With no active channels abstain. There is no implicit uniform prior.
4. For assertion e and each addressed role occurrence i ending at vertex u
   add its permitted
   weights to u→e and e→u separately. Omit forbidden directions. Keep
   repeated occurrences distinct before addition. Literal role values have
   no implicit vertices. Add explicit mention,
   membership and similarity channels with source selectors, thresholds
   and revisions. Use the same active-channel formula per outgoing row,
   with its own coefficients. A k-role channel shares its mass across
   occurrences. For weights 2,1,1 pointing to A,B,B respectively the row
   gives A and B one half each. A zero row is dangling.
5. Run the walk below. Rank passage occurrences by descending walk mass
   and stable key. The full view includes every eligible passage, even
   outside dense top-k. An induced candidate walk filters before row
   normalization and declares its restricted universe. It can miss bridges.
6. For optional rank fusion use the union of declared ranked lists. Add
   γⱼ/(c₁ + rankⱼ) for each present item with fixed nonnegative coefficients,
   positive c₁ and no term for an absence. Require an active weight.
   Break ties by the same key. Apply any source cap in ranked order, then
   a pinned reranker on the declared prefix. Specify whether the remainder
   is dropped or appended unchanged. Pack evidence under the declared
   reader budget with deterministic truncation and resolvable selectors.
   A reader or generated summary needs separate rights and full lineage.
   Mark literal dense fallback, numerical approximation and no evidence
   distinctly. Denial or malformed inputs cannot trigger a fallback.

BM25, metric distance, recognized-fact score, walk mass, fused rank and
reranker output have distinct types. Disclose an admitted contribution
trace with occurrence, arc, channel and iteration. For a finite iterate
the incoming contributions plus restart and dangling shares reconstruct
its score. A truncated explanation labels omitted mass. This trace gives
no logical witness, identity probability or causal effect.

## Sparse walk and checks

For n vertices and m stored arcs let Q be row-normalized with zero dangling
rows, d their indicator and P = Q + d pᵀ. With restart α in (0,1] and
β = 1−α use column vectors

```text
x₀ = p
F(x) = αp + β(Qᵀx + p(dᵀx))
xₜ₊₁ = F(xₜ)
π = α Σᵢ≥₀ βⁱ (Pᵀ)ⁱ p
```

P is row-stochastic. F preserves probability mass, and its difference on
two inputs has 1-norm bounded by β times their distance because the induced
1-norm of Pᵀ is one. Geometric convergence gives a unique fixed point π.
The omitted mass after terms 0 through h is β^(h+1). At α = 1 only seeds
remain. An incidence traversal takes two steps between participants and
allows backtracking. Replacing it by a clique changes path decay.

At step t evaluate rₜ = F(xₜ) − xₜ. The triangle inequality and contraction
give ‖π−xₜ‖₁ ≤ ‖rₜ‖₁/α. Test t from zero through the pinned limit inclusive
and return xₜ at the **first** passing step. Account for the final residual
evaluation. A certified tolerance ε requires an upper bound on the actual
residual, including normalization, matrix construction, iteration and
summation error, at most αε. Otherwise label the numeric tolerance empirical.
A gap above twice a certified bound suffices for raw order. Check every
required boundary including the first excluded item. A tie key orders the
computed scores without certifying a true gap. A certified walk gap cannot
certify a downstream generator. On exhaustion return a marked approximation
only with explicit permission, otherwise abstain. Exact arithmetic demands
an exact solver or a zero verified error.

Cross-review with the [implementation roadmap](ESKG-Implementation-Roadmap.md)
retains the first passing iterate, including t = 0, and charges the final test.
For T updates time is O((T+1)(n+m)), space O(n+m) with implicit dangling
rows. For N vectors of dimension D, exact scoring and bounded selection
cost O(ND + N log(k+1)) with O(k) selection space. Record scoring,
authorization and evidence materialization separately. Consult
[incremental maintenance](ESKG-Incremental-Reasoning.md) before reusing state.

**Counterexample.** Seed s alone, s→a and a→a. Then π(a)=β. Add a denied
edge s→h of equal weight and h→h. Walking first yields β/2 on a. Even
renormalizing the visible scores yields β/(1+α), different for 0<α<1.
Filtering after expansion cannot satisfy the admission property.

## Time, media and multiple hops

A point query filters at a fixed admitted instant. For window queries,
ordinary walk relevance permits events anywhere in the window. A demand
for simultaneity instead starts with the window and intersects the running
feasible set with each dated hop. Discard empty intersections. For an
ordered sequence start with the first event's feasible times. At each
next stage retain times t having some earlier feasible u satisfying the
declared comparison or lag. Carry joint clock assignments where correlated.
Structural hops do not advance event stages. Use product states of vertex,
stage, feasible set and any visited constraints. Require accepting stages
for temporal witnesses. Merging solely by vertex can erase the sole feasible
prefix. Two hops [1,3) and [3,5) pass an ordinary window filter but cannot
witness simultaneity. Time buckets must recheck exact membership.

Compare exhaustive short paths against bounded best-first expansion with
stable priority and explicit truncation. With B expanded states and L links
scanned, heap work is O((B+L) log(L+2)) plus feasibility and scoring.
State count may grow exponentially in depth. Expose incomplete coverage.
Test missing bridges and both branches of a comparison. Pin video track,
frame transform, clock alignment, uncertainty and region. Compare only
compatible spatial frames. Captions, OCR and the source frame share ancestry.
A theme report depends on its whole community partition and selection
controls. Rebuild on regrouping or withhold it.

## Differential and scientific gates

Keep three distinct arms and a small independent rational solver for
(I−βPᵀ)π = αp. No production extractor or walk may generate its own oracle.

| Arm | Controlled experiment |
| --- | --- |
| [Upstream HippoRAG 2](../../../third_party/hipporag/upstream/PROVENANCE.json) | Preserve d5c8329422e0a0b834a15874545cb6a74b4f9b26 unchanged. Freeze facts, recognized IDs, phrase lowercasing, passage counts, averaging, pruning, scaled min-max passage seeds, reset, edge multiplicities, isolates, passage IDs and undirected weighted PRPACK. The extracted test kernel is a separate control. |
| [Hosted Scribe](../../../machine-learning/scribe/python/galadril_scribe/official_hipporag.py) | Preserve 256 passages and 1,024 links. Record text aliasing, event links and actual dense fallback separately. Test identical text reporting different events. A cap violation is unsupported for this arm. |
| Native | First replay identical transitions and reset against upstream, with damping 0.85 mapped to restart 0.15. Compare scores under preregistered numeric bounds and tie groups before imposing native order. Then evaluate directed incidence, distinct occurrences and channel policies as separate treatments. |

Record constant dense scores, zero seeds, no recognition, isolates,
self-loops, dangling transitions, repeated roles and nonfinite input
behavior in each arm. Never alter the reference to force agreement.
Compare exact full and capped views, lexical, dense, hybrid, no retrieval,
chronology, recognition removed, passage prior removed from seeds or fusion,
degree correction and time or modality dropout under matched budgets.
Test hidden hubs, 256 denied rows preceding a readable one, a denied
1,025th link, term floods, near vectors, another tenant, protected identity
changes and broader cache warmup. Start with differing raw histories and exercise
admission. Compare stage inputs and transcript bytes against isolated replay
under cold, warm, evicted and restarted state with foreign queues full.
Revoke a discarded rival during ranking and a source
during inference. Any stale release or hidden influence vetoes promotion.

Follow the frozen [benchmark protocol](../../../benchmarks/ESKG.md) for
LongMemEval S/M including its cleaned pins, opaque chronological ingestion,
session collapse before cutoff, 30 abstention exclusions from retrieval
only and unmodified regression floors. Primary contrast is native minus
frozen dense mean session Recall@5 on S. Require the lower two-sided 95%
paired cluster bootstrap endpoint above zero for superiority, 10,000 draws
with seed 255. M repeats questions at scale. Keep oracle sessions diagnostic.

* [LongMemEval-V2](https://github.com/xiaowu0162/LongMemEval-V2) measures
  agent trajectories separately. Preserve supplied history order including
  failures, screenshots, shared histories and actual context truncation.
  Freeze reader and judge. Report task accuracy, latency and conditional
  domain results. Shared environments limit generalization.
* Keep the local HotpotQA both-supports@5 regression distinct from larger
  distractor and full-wiki retrieval. Use MuSiQue-Ans for composed support
  and MuSiQue-Full for answerability. Stratify by hop count.
* Use licensed TimeQA and ECT-QA plus late edits, boundary shifts and
  withdrawals. Measure order accuracy, exact as-of answer and stale rate.
  Compare Graphiti, DyG-RAG and TG-RAG on common tasks, GraphRAG separately
  for global synthesis. Use M3-Bench and annotated synchronized media for
  temporal overlap, region grounding and modality dropout. Compare
  HyperTSRAG with matched search over pairs and incidences where available.

With nonempty relevant set R, report distinct-unit Recall@k = |R ∩ top-k|/|R|,
all-support success, MRR (zero on miss) and nDCG@k using preregistered gains
divided by log₂(rank+1) and normalized by ideal gain. Separate zero-ideal
cases. Measure citation resolution, claim support, unsupported answers,
abstention precision and recall, coverage and false refusal. Count failures
in denominators. Keep all labels, flags, answer paths and grader IDs outside
ingestion. Freeze releases, licenses, budgets, models, seeds, environment,
resource limits and decision margins before held-out access. Report cold and
warm cost by edit type as in the maintenance protocol. No performance or
quality gate can waive authorization, replay or proof failures.
