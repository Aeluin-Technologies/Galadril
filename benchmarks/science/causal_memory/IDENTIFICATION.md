# Which direction should Amarth check for a total effect?

Freeze before enumeration. This is a separate finite decision problem.
Keep the [original comparison](README.md), inputs, prices, grades, routing
and all refusals unchanged. No population, random draw, model fitting,
test-set access, intervention, graph write or policy activation.

## Decision and assumptions

Take the existing x versus y question in a closed, authorized CPDAG with
3 or 4 observed variables and at most 4 consistent DAGs. Keep every model
consistent with the current reviewed premises, without weighting them.
Assume causal sufficiency, Markov, faithfulness and an invariant strict
precedence order on adjacent events. A priced review of an existing
adjacency is assumed to reveal its true direction independently. These are
strong design assumptions. Time order alone cannot supply an adjacency.
A missing, equivocal, recycled, unauthorized or stale observation cannot
select a branch. Reauthorize and recompute from the entire closed snapshot
after every actual review. Do not retain hypothetical findings as evidence.

The terminal outcomes are deliberately different.

* **adjustable** means every remaining graph contains a directed path
  from x to y and the existing observed-DAG backdoor verifier admits the
  same covariate set in all of them. Preserve an empty admissible set.
  Identification is conditional. No estimate, calibration, transport
  license or counterfactual follows.
* **refusal** means no remaining graph contains a directed path from x to y.
  Keep the original refusal. Never count it as a released effect.
* Mixed path status or failure to find a common sufficient set leaves the
  question **open**. This criterion does not exhaust general identification.
  A contested release blocks the new recommendation. Never predict a
  conclusion by majority vote.

Let V(S) be zero at either terminal and otherwise the minimum over offered
splitting edges e of price(e) + max(V(S forward), V(S reverse)). A missing
feasible strategy costs infinity. The largest branch always shrinks. Keep
all optimal first reviews, withhold them outside the budget, and expose
cost separately. No preference for resolving the entire DAG. Also report
the same plan without relying on the reviewed premises, using only the
offered checks. A wrong premise can eliminate the actual graph. The second
plan can flag dependence on that premise but cannot validate it.

## Locked comparison

Enumerate every nonempty labeled DAG on (x,y,z) or (x,y,z,w), including
isolated vertices. Group by skeleton and unshielded colliders, retaining
classes of size 1 through 4. Report exclusions. Use two separate strata.

1. The complete class with no premises.
2. Each original reversible adjacency in each of its two orientations as
   one correct reviewed local premise. Distinct premises remain distinct
   even when they imply the same restriction.

Offer all still reversible edges at every assignment of prices in {1,2}.
Each price vector is one instance. Both strategies see the identical
models, decisions, offers and budget. The comparator runs the original
checks at each step on affordable splitting edges and remaining budget.
It minimizes the worst remaining graph count and then price. Resolve
exact ties in its favor whenever any tied choice guarantees a terminal.
Give it the same early stopping rule as the new planner.

Primary readout at the original chain budget 2, separately by size and
stratum, among initially open instances. Count guaranteed resolutions
by both, by each alone and by neither. Report initially adjustable and
initially refused separately. Require no losses in any stratum and at
least one strict gain with **every** active model having a path before
claiming a gain in guaranteed adjustment readiness. Also give simple
readouts for every integer budget 0 through 6, the maximum cost of three
splits. For each newly guaranteed instance, count separately its active
graphs with and without a path. Those are logical obligations, not
independent trials or frequencies of true effects. Avoid pooling strata,
confidence intervals, p-values or claims about a population.

Use a separate reader based on topological orders and explicit path
blocking. Require agreement on every row including class membership,
review, costs, initial state, path counts, budget bits and all optimal
first checks. Keep mismatches as failures. No changes after inspection.
Exercise the existing chain and the indistinguishable correct and false
transfer as contract examples. They were already known before this audit.

## Basis

[Perković (2020)](https://proceedings.mlr.press/v124/perkovic20a.html)
addresses identification under background knowledge.
[Guo and Perković (2021)](https://proceedings.mlr.press/v130/guo21c.html)
show why graph counts and distinct effect functionals differ.
[Choo and Shiragur (2023)](https://proceedings.mlr.press/v206/choo23a.html)
study subset search with ideal interventions. The present finite
directional review and sufficient backdoor criterion use a different
observation model. They do not implement an ideal intervention or a
complete MPDAG identification algorithm.
