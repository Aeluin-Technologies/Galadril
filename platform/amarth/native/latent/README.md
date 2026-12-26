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
