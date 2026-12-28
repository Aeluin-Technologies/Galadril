# Intake as a negative control for linkage

The [split allocation design](../../../../docs/src/science/amarth/split-allocation.md)
preserves an intact Gaussian intake before linkage. No arm can improve these
measurements by processing receipts. Evaluate the identical projection once
per interface and method. Repeating that result eight times would overstate
the sample size. This development harness checks the input contract by
construction. It does not exercise a deployed arm's permissions or prove
that a generic router excludes linkage data.

Run these targets on BuildBuddy.

* `//benchmarks/science/cooperation/intake:contract_test` checks the two
  graph classes and exact nonidentification examples below.
* `//benchmarks/science/cooperation/intake:development` runs the pinned
  [causal-learn profiles](../../../../platform/amarth/STATIC.md) alongside
  the direct [reference calls and scorer](../../../../platform/amarth/tests/static_panel/README.md).
  The result is a descriptive replay. An execution or decoding failure,
  unexpected refusal or unequal matrices at an eligible size fails the
  replay after recording the results.

## Population and evidence

Use the [custodian](../../allocation/README.md) with the public development
key `public development tests only!!!`, split `development` and indices
0 through 99 inclusive. Pass P, Q, M and R only to the provider. The
SHA-256 input digest covers ASCII `intake/PQMR/v1`, a zero byte and the
ordered row-major little-endian binary64 values. The test records the
candidate matrices before grading each environment. The generator and
grader run within the trusted development process. It cannot provide
independently sealed confirmatory evidence.

Each environment has two overlapping sizes. Never pool them.

1. Preserve all 24 original bookings in register order. Amarth requires
   at least 256 independent observations. Count the dimension refusal
   on every method. A direct fit on 24 rows is exploratory.
2. Append 232 distinct Gaussian intake rows from the same structural
   model, verifying the complete original prefix. These extra measurements
   are exclusive to the 256-row feasibility check. They never enter the
   allocation or linkage analyses.

For stable PC and FCI use Fisher Z at 0.01. For GES use Gaussian local
BIC with penalty coefficient 0.5. All use causal-learn 0.1.4.8. PC is the
prespecified comparison. GES and FCI are feasibility checks. FCI targets a
different graph family. Count each pair of direct and adapter calls on a
single environment as dependent. The output `intake.jsonl` contains 1,200
attempts with separate statuses, native marks when available, input digest,
warning categories, wall times and scores. The direct call precedes its
wrapper, so the times include unequal cold-start costs.

## Equivalence and scoring

The [grader](equivalence.py) enumerates all eight orientations per tree.
Each unshielded collider must agree with the generating tree. For a PAG
also consider bidirected and undirected edges, giving 64 assignments before
filtering. Keep only ancestral graphs. A vertex incident to an undirected
edge cannot have any arrowhead. A tree has no directed or almost directed
cycle. Every pair of nonneighbors has a separator on its unique path.
There are no shielded triples. Hence the unshielded colliders and skeleton
determine equivalence by [Ali, Richardson and Spirtes, Theorem 3.7](https://arxiv.org/abs/0908.3605).
The data are selection-free. The unrestricted PAG reference allows MAGs
with selection, since the upstream profile receives no such restriction.

| Generating tree | Equivalent DAGs | CPDAG | Equivalent MAGs | PAG |
|---|---:|---|---:|---|
| P → M ← Q, M → R | 1 | P → M ← Q, M → R | 4 | P o→ M ←o Q, M → R |
| P → M → R ← Q | 2 | P – M → R ← Q | 10 | P o–o M o→ R ←o Q |

Micro-average adjacency and compelled endpoint counts within each cell.
A definite mark on an ambiguous true endpoint counts separately as
unsupported. A missing graph misses every target adjacency and compelled
endpoint. Precision is undefined without predictions. Structural Hamming
distance counts each changed unordered pair once within its own family.

## Two exact refusal challenges

The [binary models](identification.py) use independent uniform draws
thresholded at the stated probabilities. Enumeration checks equality
of observed laws and disagreement under intervention, following the
identification criterion of [Bareinboim and Pearl](https://proceedings.mlr.press/v31/bareinboim13a.html).

* **Hidden selection.** A fair hidden bit U sets treatment propensity
  to 1/4 or 3/4. Order the outcome success probabilities by (T,U) from
  00 through 11. The two tables are (4,12,4,12)/16 and (5,9,7,11)/16.
  Both yield the observable joint law (5,3,3,5)/16 for (T,Y). The effects
  of forcing treatment are 0 and 1/8.
* **Missing target outcomes.** Source treatment and outcome are independent
  fair bits. Target treatment is an independent fair bit. The hidden target
  response probability under control is 1/2, and under treatment is either
  1/2 or 3/4. All eight observable cells have probability 1/8 in both
  models. The target effects are 0 and 1/4.

Either pair requires abstention without further assumptions. These exact
examples establish ambiguity. They do not measure an arm's refusal rate.

## Development replay

[BuildBuddy](https://app.buildbuddy.io/invocation/945e4095-cbae-4169-a4bd-abf2884456ef)
ran `development` in 11.5 s on grouped source tree
`88c6af21649ad440d41290a9300142b637a8f3e5`. The two collider strata
contained 57 and 43 environments. The table shows direct provider results.
All 300 wrapper calls at 24 observations refused on dimensions. Their
unconditional recalls and F1 scores were zero, with mean SHD three. At 256
observations the wrappers matched all 300 native matrices. No provider
warnings or execution failures were recorded.

| Rows | Method | Collider | Adjacency F1 | Endpoint precision | Endpoint recall | Endpoint F1 | Unsupported marks | Mean SHD | Exact |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|
| 24 | PC | M | 0.587 | 0.588 | 0.058 | 0.106 | 0 | 2.825 | 1/57 |
| 24 | PC | R | 0.723 | 0.500 | 0.093 | 0.157 | 16 | 2.256 | 1/43 |
| 24 | GES | M | 0.913 | 0.827 | 0.754 | 0.789 | 0 | 1.123 | 36/57 |
| 24 | GES | R | 0.892 | 0.674 | 0.721 | 0.697 | 20 | 1.302 | 24/43 |
| 24 | FCI | M | 0.587 | 0.611 | 0.048 | 0.089 | 0 | 2.825 | 1/57 |
| 24 | FCI | R | 0.723 | 1.000 | 0.186 | 0.314 | 16 | 2.163 | 1/43 |
| 256 | PC | M | 0.994 | 0.994 | 0.982 | 0.988 | 0 | 0.088 | 55/57 |
| 256 | PC | R | 0.996 | 0.989 | 1.000 | 0.994 | 2 | 0.047 | 42/43 |
| 256 | GES | M | 0.983 | 0.976 | 0.965 | 0.971 | 0 | 0.211 | 51/57 |
| 256 | GES | R | 0.985 | 0.977 | 0.977 | 0.977 | 2 | 0.163 | 39/43 |
| 256 | FCI | M | 0.994 | 0.991 | 0.982 | 0.987 | 0 | 0.088 | 55/57 |
| 256 | FCI | R | 0.996 | 0.989 | 1.000 | 0.994 | 3 | 0.093 | 42/43 |

The direct PC run recovered two complete classes out of 100 at the
original size. Direct GES recovered 60 there and also made 20 unsupported
endpoint assertions in the R stratum. At 256 observations PC recovered 97
classes and GES recovered 90. FCI recovered 97 PAGs. Any difference between
sizes involves 232 additional subjects. None of these descriptive results
establishes a gain from cooperation, qualifies small-sample use or supports
choosing a method after inspecting the current outcomes.

A post hoc paired calculation contrasts direct GES with direct PC on
exact CPDAG recovery. For each size and method, key the indicator of zero
SHD by decimal environment index. Use [paired](../../metrics/comparison.py)
with PC as reference, GES as candidate, seed 20261228 and 10,000 draws.
At 24 rows the mean difference is +0.58 with central 95% bootstrap interval
[+0.48, +0.68]. At 256 it is −0.07 [−0.12, −0.02]. These intervals are
descriptive and unadjusted for multiplicity or post hoc analysis.

After qualifying the import path to avoid a collision with another
`report.py`, [an uncached replay](https://app.buildbuddy.io/invocation/21c9aafd-7649-4711-addc-afc43c24eb68)
on source tree `93c388de54b63e27e6f872f7c9fa40583f474cb9` reproduced all
1,200 records except elapsed times. The final archive SHA-256 is
`773965756959553eda51cc9081c4efd78609a25347289fc8eeccd364c3a302bc`.
