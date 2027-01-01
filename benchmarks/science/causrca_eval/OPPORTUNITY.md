# What can better selection and verification recover?

Freeze a **retrospective diagnostic**, downstream of [TRIAGE](TRIAGE.md).
All outcomes are already exposed. The original selective policy, its
uniform controls, splits, costs, input views, labels and scores stay
unchanged. No further fitting, simulated readings, algorithm search,
significance tests or deployment. Do not reopen CausalRivers.

Require the existing actions digest
`84f200495b8f6bf878b041bc65bb37f473469fd86558d1fe847d5e923641e7c4`
before evaluation labels. Reproduce the original complete score digest
`dc4d54dcbe7e6f57dcb9b64896aee76b039147ec99ba686f7a453e98a197d689`
before releasing aggregates. Repeat the flat and ESKG agreement check.
No new provider or individual traces. Use exact rational arithmetic.

## Which incident gets reviewed?

Use provider G and K = 7 on the same 14 validation and 14 test runs,
separately. Check eligibility of all 14, exactly seven calls, one scenario
per subsystem per split and the original uniform draw without replacement
at the boundary. Keep **each realized subsystem count** fixed. Compute
expected MAP@3 of the following allocations, averaging *after* optimizing
at each integer count. Also report each subsystem separately with its
actual size as denominator.

1. Reallocate uniformly within the subsystem.
2. Keep the sealed policy.
3. Allow hindsight ordering of the single and multiple alarm strata
   inside each subsystem. Use the actual average paired AP gain of each
   cell, keeping randomization uniform inside it.
4. Allow hindsight ordering of individual paired gains within each
   subsystem, breaking ties uniformly. Spend the exact count even if
   marginal gains are negative.

By exchange, 3 and 4 are sharp empirical ceilings under these constraints.
Their differences from 2 and from one another quantify room for better
stratum ordering and for discriminating within strata. Subsystem identity
and realized gains are privileged. None of these ceilings is a policy.
Compare to the original uniform allocation and the original global hindsight
bound, which may leave slots unused. Cross-check by direct subset enumeration.

## Can checking graph candidates fix the ranking?

Separate question at **full** coverage, independent of allocation. For
each run, take the actual autonomous ranking A, supplied expert parents
of the active alarms and the original manipulated set. Reproduce G. Compute
two outcome-informed AP@3 ceilings.

* U allows stable promotion of any subset of the direct parents already
  in A. Promote exactly the true ones. Moving a hit earlier through misses
  cannot hurt AP. Moving a miss back cannot hurt it either. Validate by
  enumerating subsets of at most three parents. Only the first three
  promoted items can matter when more are selected.
* V allows reordering all of A. Move all present hits to the front, giving
  min(3, present hits) / min(3, manipulated channels).

Report A, G, the official expert control P, U, V, and partition 1 − G
into U − G (selection among graph candidates), V − U (restriction to
that operator), and 1 − V (missing ranking support). Retain withdrawals
as zero and count cases missing any true channel, joint recovery in three,
and top-one corrections and regressions. Report the two evaluation splits
and their subsystems. Do not assert that a perfect check is available,
that this partition identifies a causal mechanism or that the two sets of
bounds can be added. Public outputs contain aggregates only.
