# Amarth discovery

Draft 1 · `amarth.discovery/1` · opt-in candidate generation.
No discovery operation returns an identified effect. Apply the
[graph checks](Amarth-Graph-Model.md) independently to each imported result.

## Request and result

A DiscoveryRequest binds the admitted study, variable and unit definitions,
population and inclusion event, independent sampling unit or dependence
model, missingness and measurement assumptions, time grid and lag horizon,
interventions, context and relation schema where relevant, background
restrictions, method profile, test or score definition, split, random tape
and work ceilings. Require explicit Markov, faithfulness, sufficiency,
selection and stationarity premises where used. Unknown cannot satisfy a
required premise. Permit separately labeled sensitivity scenarios. Freeze
the comparison protocol before search. Refuse an unavailable method
without substituting another.

The native Discovery port accepts a validated request, bounded evidence
view, cancellation and work budget. It returns a tagged candidate, no
usable evidence, incompatible design, conflicting evidence, incomplete
search, invalid adapter response, cancellation or execution failure.
Record multiple independent axes for search completeness, structural
validation and uncertainty. A completed search with zero surviving
edges differs from no testable pairs. Authorization failure discards
private outputs under the [release protocol](Amarth-Architecture.md).

A candidate binds a graph or parent-set result, assumption statuses,
possibly competing separators, oriented and ambiguous triples, ordered
rule witnesses, matrix mapping, method parameters, tested family,
sample and mask revisions, scores, uncertainty and coverage by stage.
Include attempted, failed, pruned and unavailable tests, deepest
conditioning set, path caps, solver convergence and resource receipts.
No failed test proves independence. Explicitly flag truncation whenever
a cap prevented required work. A deliberately smaller target such as
a fixed lag horizon is a new task, with sensitivity to omitted history.

## Selection by design

| Profile | Scientific scope | Differential challenge |
| --- | --- | --- |
| [PC-Stable](https://jmlr.org/papers/v15/colombo14a.html) | Independent units, faithful sufficient DAG, no selection, valid conditional independence (CI) tests. Learn a skeleton and candidate CPDAG. | Compare classic PC under column permutations and multiple separating sets. |
| [FCI and RFCI](https://arxiv.org/abs/1104.5617) | Faithful acyclic source with possible hidden causes and consistent selection conditioning. FCI refines using Possible-D-SEP, resets provisional orientations and uses discriminating paths and [complete rules](https://doi.org/10.1016/j.artint.2008.08.001). RFCI performs local retests and can retain extra adjacencies. | Reproduce agreement and disagreement in Figures 2 and 3. Depth-capped FCI cannot be labeled RFCI. Keep RFCI-PAG separate. |
| [GES](https://www.jmlr.org/papers/v3/chickering02b.html) | Forward inserts then backward deletes with legal equivalence-class operators. Require a decomposable, score-equivalent and locally consistent score, suitable sampling model and perfect map for recovery. | Compare Gaussian BIC under covered reversals, redundant parents and singular fits. |
| [LiNGAM](https://jmlr.org/papers/v7/shimizu06a.html) | Independent non-Gaussian disturbances, sufficient linear acyclic model, no selection. Bind estimator variant and convergence. | Replace innovations with Gaussian noise or add shared errors. Withdraw unique-direction interpretation when assumptions fail. |
| [NOTEARS](https://arxiv.org/abs/1803.01422) | Optimization comparator. Preserve objective, scaling, penalty, optimizer status, threshold and both weighted and thresholded graphs. | Rescale one feature and insert a tiny cycle. Require an independent acyclicity check. |
| [PCMCI+](https://proceedings.mlr.press/v124/runge20a.html) | Regular stationary sufficient series with valid serial CI, acyclic within-tick mechanism, adequate histories and sampling. Preserve time-series equivalence marks. | Autoregression plus contemporaneous collider plus two lags per pair. |
| [LPCMCI](https://arxiv.org/abs/2007.01884) | Stationary acyclic series allowing latent common causes. First profile excludes selection. Preserve time-series PAG, ancestor passes and conflicts. | A latent input affects two series with staggered delays. Chronology alone cannot establish directness. |
| [JCI](https://jmlr.org/papers/v21/17-123.html) | Bind a base learner and record pooled model, context exogeneity, absence of context-system confounding and context dependence assumptions individually. | Outcome-dependent site referral violates exogeneity. Refuse unsupported selection and learner combinations. |
| [ICP](https://arxiv.org/abs/1501.01332) | Target-specific invariant mechanism across environments. Return tested and accepted parent sets and intersection. If true parents are tested at valid size α under invariance, acceptance implies containment of the intersection in true parents, with probability at least 1−α. | Separate no accepted set, empty intersection, weak shifts and direct target intervention. Screening out the true set removes this guarantee. |

## First native search and adapter boundary

1. Start with a synthetic d-separation oracle on small DAGs for algorithm
   tests only. For each conditioning depth freeze adjacency, consider
   subsets from both endpoint neighborhoods excluding the other endpoint,
   and batch all removals. Store separator witnesses. Stop when no
   eligible neighborhood remains. Preserve isolates.
2. For each unshielded triple X–M–Y, enumerate the declared conservative
   separator family from the final endpoint neighborhoods plus recorded
   witnesses. Orient a collider only if separators exist and all omit M.
   If all include M, mark a noncollider. Otherwise retain ambiguity.
   Batch compatible Meek implications with premises checked, protecting
   ambiguous triples. Reject conflicting heads, cycles or newly forbidden
   colliders. Validate the whole class before returning a CPDAG. A partial
   orientation stays partial.
3. For statistical CI, bind the null, test variant, sampling unit, sample
   mask, rank, residual degrees of freedom, threshold and multiplicity
   policy. Flag singular designs, insufficient cells and invalid serial
   assumptions. Symmetric X and X² challenge linear partial correlation.
   Keep raw p, adjusted q, signed statistic, stability and calibrated
   probability as distinct optional quantities. Adaptive screening or
   consensus needs its own error analysis.
4. Use optional isolated adapters for Tigramite PCMCI+ then LPCMCI,
   causal-learn FCI and offline pcalg comparisons. Pin versions and
   explicit settings including selection rules, depth and discriminating
   path limits. Preserve source, target and lag tensor order, self-history,
   mirrored lag-zero marks, special conflict codes and interim marks.
   Reject shape, alias, transpose or mirror errors. Round-trip an
   asymmetric graph and permuted input. Never infer raw p from q.
5. Partition by authorized unit, source and regime before alignment.
   Require a design for pooling, masks, interpolation, gaps and changing
   membership. A complete-case filter can itself select a collider.
   For independent fair X and Y, inclusion iff X=Y creates perfect
   association without a population effect. FCI has no general remedy
   for varying selection rules or recovering excluded outcomes.

## Relational profile

Use [Negro et al., UAI 2025](https://proceedings.mlr.press/v286/negro25a.html)
and [Algorithm 1 and Appendix C](https://arxiv.org/pdf/2507.01700).
Restrict the first RelFCI comparison to known schema, cardinalities and
observed skeleton, acyclic faithful dependencies bounded by h hops, hidden
attributes, no selection and no latent descendants of latents. Use the
strong descendant restriction even where an immediate-neighbor reading
would be weaker. Protected memberships and uncertain joins do not qualify
as hidden attributes. Determine design eligibility from admitted metadata.

- For each base perspective build legal paths and terminal sets under
  bridge-burning semantics. Exclude ground items reached earlier on that
  traversal. Track path intersections and shared occurrences. A user's
  own sentiment and the sentiments of other users reacting to the same
  post are separate variables. Multiplying joined rows cannot increase
  the independent sample count.
- For synthetic reference tests build a latent abstract ground graph,
  marginalize to a maximal ancestral abstract ground graph, and compare
  class marks by perspective. On the search side generate potential
  canonical dependencies through 2h, allowing two h-hop branches through
  a hidden parent. Initialize partial ancestral abstract ground graphs
  with circles. Index each edge manifestation by supporting dependencies.
- Test increasing conditioning sizes over both adjacencies, update
  unshielded triples and revisit separations during collider detection.
  Apply relational bivariate orientation, known noncollider, cycle
  avoidance and Meek 3 rules, then FCI R4 through R10 as specified.
  Propagate deletions and marks across perspectives with support checks,
  retaining other justifications. Reject contradictions. Emit one partial
  ancestral relational model plus all perspective mappings.
- Compare [the authors' implementation](https://github.com/edgeslab/RelFCI)
  and RCD on the paper's Figure 2 and vary cardinality, duplicate joins,
  shared posts, hidden chains and missing memberships. Score unique
  dependencies and perspective endpoints separately. The oracle experiment
  cannot establish CI validity on a single dependent network. Empirical
  use requires independent networks or qualified dependence-aware tests.

## Planning costs

For p variables, maximum tested pool d and cap k, a single skeleton sweep
can request up to p(p−1) Σ from j=0 to min(d,k) of binomial(d,j) tests
before conservative retests. Early d can equal p−2. Dense regression
costs O(n(j+1)² + (j+1)³) per test for n rows. Dense kernel methods may
need O(n²) memory and O(n³) work. Possible-D-SEP and GES neighbor subsets
can grow exponentially. ICP can require 2^p fits for p predictors.
A dense NOTEARS exponential is cubic in p per step. Lag tensors cost
O(p²(L+1)) entries for maximum lag L before history subset search.
Relational paths can grow as Σ b^i through i=2h for branching bound b,
before attribute expansion, intersections, grounding and CI. Meter tests,
path extensions, ground fanout, fits, transfers and bytes independently.
Stop with a typed incomplete result on exhaustion. No untested edge is
evidence of absence.
