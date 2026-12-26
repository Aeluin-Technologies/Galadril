# Private Amarth scoring

Run the package's two small test targets with BuildBuddy. The library is
private and test-only. It imports the existing benchmark contracts and
metrics and has no engine dependency. Never mount this package, reference
keys or generator state in a worker. The caller must enforce worker
isolation and seal predictions, including failure dispositions, before
the private coordinator opens references.

- `evaluate` compares a complete keyed cohort under one frozen event
  definition. Use separate cohorts for discrepancy alarms and any
  classification of a particular missing factor. Empty truth roots exclude
  only the ranking task. Abstentions and failures miss eligible roots and
  positives. Answered risk is conditional classification error. Brier and
  ten equal-width reliability bins use submitted event probabilities only,
  with the right endpoint 1 assigned to the final bin. Never submit p-values,
  q-values or rank scores as probabilities.
- `effects` requires one estimand, scale and nominal level. Compare points
  only against known synthetic effects. A reference of None denotes verified
  nonidentification. Record unsupported claims and missed estimands separately.
- `structure` uses aligned directed layers. It preserves the existing
  directed SHD, exact lag F1 and unique-delay convention. Its separate
  multi-lag MAE minimizes absolute error over maximum-cardinality matches
  for each ordered pair including self-history. The per-pair bound is 512
  lags per side and the dynamic program costs O(mn) time and O(max(m,n))
  space. Skeleton F1 excludes loops. Orientation is the fraction of common
  non-loop adjacencies with the same set of directions. Do not orient a
  partial class or collapse a bow for this scorer.

Run each shift regime separately on the same preregistered cohort. Use the
existing paired block scorer for valid paired comparisons. Preserve the
official causRCA and CausalRivers results in their own columns. The
synthetic tests exercise scoring arithmetic and a swapped reference key.
They cannot certify execution isolation, a release fence, external benchmark
performance or any engine's accuracy.
