# Synthetic cut qualification proposal

Isolated Rust tests only, under [Contracts](../../../docs/science/Contracts.md).
The two repositories exchange one reviewed ASCII fixture. No services,
external data, production conversions, cross-repository runtime dependency
or authorization capability.

## Upstream and audit

LI's no-argument `li-inference` example `cut_fixture` admits synthetic X,
solves the two admissible complete matchings and generates 1,024 seeded
categorical draws per revision. States are empty by design. Each A and
each B appears once per partition. A0 and A1 are distinct target units.
The restricted producer has no downstream measurements or scorer.
Commit its exact output, source revision, command and SHA-256 digest.
Regenerate offline and compare bytes. The consumer additionally checks
the entire reviewed tape against immutable fixture bytes before parsing.
That equality is a local audit check, never proof of provenance.

The file is bounded to 96 KiB with strict ASCII, one space between tokens,
LF including the last line. Header and first run begin as follows.

```text
li-cut-fixture-v1 0 local-synthetic A0 A1 B0 B1 states-none splitmix64-42-cdf52-v1
run 1 g1 none X1 match1 match-v1 3 1 finite-exhaustive 1e-12 0
support 0101 0.75
support 0110 0.25
draw 0 0101 0.0009765625
```

Draw ordinals are contiguous 0 through 1023. The second run has revision
2, generation g2, predecessor 1, root X2, factor match2 and likelihoods
1 and 3. Both retain model match-v1. Exact weights are normalized
likelihoods under a uniform prior. The parser checks both support members,
order, tolerance, zero unresolved mass, complete partitions, exact
per-draw weight and both runs. No missing member, extra record, unknown
variant, nonfinite value, overlap with Y roots or feedback is admissible.

## Downstream and oracle

The test-only Galadril consumer keeps X and Y contributions disjoint.
Conditional on U the synthetic measurement model uses no additional X
information. For each reviewed matching instantiate one fresh complete
binary cohort. Sixteen fixed units cover all four-bit tuples once.
Two additional units A0 and A1 receive treatments 0 and 1, auxiliary
bits zero, and outcomes 0 and 1 from B0 and B1 respectively under
straight matching. Crossed matching reverses the outcomes. One explicitly
ineligible excluded unit supplies mandatory selection controls. The
hypothesis is the saturated observed DAG ordered treatment, adjustment,
feature, outcome. Treatment is exogenous, all other axes may respond to
it. Assume independent sampling, consistency, unit weights, no selection
within the eligible population and no hidden confounding.

Use a separately bound synthetic knowledge-contract owner and the real
`amarth_cohort::estimate` operation, including the native checked graph,
identification, proof replay, full support and terminal fence. Bind every
input root, revision, full partition, operation, draw assignment, target
and measurement mapping. The independent expected roster comes from the
fixed scenario. Proposals cannot define their own completeness. Aggregate
privately only after all moves pass. Recheck all roots and controls before
reuse and final acceptance in this test model. No live release claim.

The common estimand is the binary intervention risk under treatment 1.
Expected conditional plug-in risks are 5/9 and 4/9. Under η=0 pool the
two risks with q(U|X), yielding 19/36 then 17/36. This tests cut propagation
of conditional point estimates, not posterior sampling over mechanisms.
For binary predictive draws report within variance E[p(1-p)] and between
variance Var(p), checking their sum against pooled Bernoulli variance.
For the empirical mean of the same two evaluated risks, compare tape
frequencies to exact masses, report signed error and reference Monte Carlo
standard error sqrt(Var(p)/1024). Never recount repeated draws as new
observations. This is distinct from estimator sampling uncertainty.

## Rejection and correction

Changing only Y swaps the B values and reverses the pooled risk while
upstream support and ordered draws stay byte-identical. An X correction
replaces the full root binding and forces fresh review and computation.
Refuse old state even if the partition is unchanged. Check false root
aliases, incomplete manifests, missing empirical support, denial of a
discarded exclusion, late revocation, altered intervention or population,
and a bow obstructing just one positive-weight branch. No complete point
result on refusal or obstruction. Retain the unresolved mass for scientific
conflicts without renormalizing. No private diagnostic on authority loss.
