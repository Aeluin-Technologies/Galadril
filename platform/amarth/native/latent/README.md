# Amarth latent mechanisms

This standalone crate operates on an admitted study and checked graph from
`amarth_graph`. See [latent factors](../../../../docs/science/amarth/Amarth-Latent-Factors.md)
and [shared admission](../../../../docs/science/Contracts.md).

## Scope

* `explain` checks one declared three-vertex motif in a DAG. Keep competing
  explanations separately, including the mandatory rival requiring no new
  factor. The caller supplies immutable manifests for assumptions, supporting
  and conflicting observations, a refutation test, and a discriminator or
  bounded unsuccessful search. The graph and cut must match. A residual,
  bidirected edge or unresolved endpoint cannot manufacture a vertex.
* `diagnose` screens three or four **distinct** standardized reflective
  instruments. The host checks instrument identity and supplies simultaneous
  uncertainty. Squared loadings use the first three instruments as anchors
  for the calculation only. Compatibility means the checks did not refute
  the restrictions. Sign, rotation and permutation ambiguity remain separate
  from identification. `compare_calibration` needs paired external standards.
* `filter` performs one binary forward transition and update. The caller
  partitions trajectories, pins the initial law and supplies the last
  filtered probability. A gap requires an ignorable missingness assumption.
  The scalar interface rejects an update when reconstructing the other
  tail by subtraction would disagree with its independently computed mass
  by more than 32 times machine epsilon in relative terms.
  Late observations need retrospective replay. Never carry state across a
  change of identity draw, calibration, authority, study or model revision.
* `compare_regimes` tests a prespecified break at the first confirmation
  tick. Compare the stationary training law with a transition-only change
  and a sensor-only change. Freeze all three laws, the initial filtered
  state, trajectory and schedule in the assumptions manifest. Supply an
  admitted dynamic motif, a sensor-drift rival and a proposed future-block
  discriminator. Every slot must refer to the same instrument and hidden
  process in the same graph and cut. Extra incoming parents require a richer
  law and stop this comparison. On an ignorable gap all models advance
  without scoring. Each branch carries both posterior probabilities and
  scores the probability of the opposite reading directly. An impossible
  reading refutes only the corresponding
  fully specified model. Precision loss invalidates the comparison. Brier
  scores use predictions made before each observation. Equal scores cannot
  distinguish causes. No significance or change-location claim follows.

The host resolves every manifest and checks actual membership, provenance,
authority, temporal availability and obligation inheritance before input
and again at release. The kernels have no persistent state or effect port.
They do not fit models, issue intervention claims, create identities or
demonstrate deployed isolation. A changed input requires fresh evaluation.

## Checks and cost

Run `bazel test --config=remote //platform/amarth/native/latent:latent_test`.
The deterministic tests include a rotated representation, signed loadings
from 32 generated panels, a small nonzero tetrad, gain and intercept changes,
a missing versus negative reading, state label exchange, incompatible motifs,
and mismatched study, graph and tenant revisions. The tests use synthetic
inputs and exercise no external scientific adapters.

Motif checks use three vertex lookups and at most two edge scans. Numerical
checks use fixed-size arrays and a bounded number of arithmetic operations.
The regime comparison checks up to 128 successive motifs with constant
working memory. Its test oracle independently sums the integer weights of
all hidden paths for each prefix of the 80 four-tick binary or missing
sequences with at least one reading. The 240 model scores must agree within
an absolute tolerance of 1e-14. Another fixture exhibits identical positive
records under a changed transition and a flipped sensor, even as the
stationary model fails at the first reading.
Independent runtime profiling, blinded comparisons against fitted linear and
switching baselines, and host-level permission and replay tests remain open.

## Finite frames and measurement checks

`compare_inclusion` requires a binary inclusion hypothesis and a proposed
sampling-frame discriminator. Resolve the authorized eligible, included
and rival counts against the same immutable manifest. Use joint cells
(X,Y) in order 00, 01, 10, 11 on one measurement scale. Never fill denied
cells with zeros. The caller must check unit membership and alignment.
Nonempty totals and cellwise containment are necessary but insufficient
evidence of membership. An eligible frame [1,1,1,1] retaining only matches
and a frame [1,0,0,1] with complete inclusion have identical visible laws.
Only the former loses two eligible cells. No weighting or population
recovery follows. Tests compare all 6,400 ordered pairs of nonempty tables
with cell counts in 0 through 2 against greatest-common-divisor reduction.

Run `verus --crate-type=lib src/frequencies.rs` here. Verus
0.2026.10.04.426d8b0 verified both executable functions with zero errors.
The four-cell total stays below 2^34. Widened cross multiplication agrees
with integer arithmetic and preserves zero-cell agreement for equal
fractions with positive denominators. The proof excludes host admission,
table assembly, graph validation and floating-point arithmetic.

The original calibration check missed a gain difference of one between
[1e16,0] and [1e16,1] with zero uncertainty. The corrected comparison keeps
roundoff residuals through threshold subtraction and refuses intermediate
overflow. It agrees with 7,203 integer reference cases. Separately, exhaustive
enumeration of five fair binary structural roots generates 256 four-sensor
panels with independent noise. All squared loadings agree with the generating
coefficients within 1e-14. Sharing one noise source in the adverse fixture
violates the tetrad restriction. These are population checks on synthetic
models. Sampling uncertainty and real-world calibration remain unqualified.

## Local diagnostic timing

At source revision `037fbed9`, Darwin arm64, rustc 1.99.0, compile the
graph with `rustc -O --edition 2024 --crate-name amarth_graph --crate-type lib`
and link it via `--extern amarth_graph` into `rustc -O --edition 2024 --test
src/lib.rs`. Test binary SHA-256
`581ce8fe8ae26fca73e73124b965e085cec2788e9e957cdd5df2c6bfc1f4cf76`.
Run all 28 synthetic tests with `--test-threads=1 --quiet` sequentially in
101 fresh processes. All passed. After one warmup, nearest-rank percentiles
from spawn through wait, including test harness and reference calculations,
were measured by a monotonic timer and child wait4 resource accounting.

| Metric | p50 | p95 | p99 |
| --- | ---: | ---: | ---: |
| Wall ms | 4.514 | 4.846 | 5.522 |
| User plus system CPU ms | 4.038 | 4.300 | 5.052 |
| Peak RSS bytes | 2539520 | 2555904 | 2572288 |

The warmup took 5.008 ms. Filesystem caches were uncontrolled. These local
suite measurements do not establish isolated kernel latency, distributed
throughput, performance gains or deployment readiness.
