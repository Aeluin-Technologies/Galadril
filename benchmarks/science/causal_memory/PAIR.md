# Which part of the old loss gap was due to planning?

One retrospective decomposition of [the frozen noisy path comparison](PATHS.md).
The original outcomes are known. This is a new diagnosis of an exposed
result, never a new validation population. Keep the primary analysis there
unchanged. No release of new river data, no additional simulations, training,
calibration, activation or threshold search. Do not use the East measurements.
Lock the following calculation before deriving the new action tables.

## Fixed inputs and contrasts

Use the original 128 proposals and 128 possible seven-arc worlds per proposal,
local reachability target and product distribution. Use exactly the old
720 answerable questions across 60 panels. Keep both unavailable panels
(24 questions) outside probability scores as before. Verify SHA256 before use.

| Input | SHA256 |
|---|---|
| Original actions, noisy.tsv | `448c67cf82eae058b7f65779a3e2c2e638c166c1ef6e8c271a457f55b8f24f24` |
| Original private projection, paths.tsv | `3283d03f77286773096c85cd878b88086797bd134d2786e0c139b0e7ca18519c` |
| Original scores, probability.json | `10e606c5869cb61d82f76cdf3deaa9ca07eacb7511ef8cb5e060d8845df15529` |

Keep price 1/100 per requested direction, at most two per branch. No repeated
direction. Compute plans with stipulated independent reliability 4/5.
Grade by integrating possible replies at 4/5 and 1/2 without replanning for
the stress regime. Do not infer sensor reliability from these numbers.
Score the already defined product-model census separately as a mathematical
check. Evaluate the unchanged no-purchase control and six policies.

* Objective B is expected summed binary Brier plus price.
* Objective D is expected unit error or 1/4 abstention loss plus price.
  Abstain at ties, keeping the probability forecast. The conversion from
  money to loss units is stipulated separately for each objective.
* For each objective compare one-step optimization repeated at most twice,
  best fixed set (all 29), and optimal contingent acquisition with at most
  two readings. The latter covers all 344 trees including stop. Minimize
  expected loss, then expected number of readings, then the lexicographic
  action tuple (first, continuation after no, continuation after yes).
  Use ascending indices for a fixed pair. Stop sorts before any question.
  For greedy comparisons break ties at the immediate horizon only.

The main diagnostic is D contingent minus D fixed **priced decision loss**
on the exposed questions at 4/5. Lower is preferable. Compare D contingent
to D greedy to isolate planning and to B contingent to isolate the objective.
Retain the original B greedy vs B fixed contrast. Report all policies in both
regimes including coverage, Brier, calibration, errors, abstention transitions,
corrections, regressions, expected purchases and cost. No confirmatory
inference on these dependent questions, even if a difference is favorable.
A lower nominal objective is a theorem under the assumed model, not an
empirical advantage on a different distribution.

## Verification

A separate reader must reconstruct all trees from the written model and
match each action and exact posterior before scoring. The B greedy and B
fixed blocks must reproduce the archived bytes. Encode mask and prior then
seven columns per block (first, no, yes, four leaf probabilities in binary
order) in B greedy, B fixed, B contingent, D greedy, D fixed, D contingent
order. Use the existing score reader with the appropriate two blocks at
a time and check the archived scores. Report compute separately from paid
measurements. Never ship this table as a live decision rule.

[Heckerman et al.](https://heckerman.com/david/HHM93ieee.pdf) analyze
nonmyopic information value. [Krause and Guestrin](https://arxiv.org/abs/1401.3474)
distinguish observation plans from subsets. [Agrawal et al.](https://proceedings.mlr.press/v89/agrawal19b.html)
motivate a target-specific structural question. Here observations are
fallible reports about edges. They are neither interventions nor proof
of a causal mechanism.
