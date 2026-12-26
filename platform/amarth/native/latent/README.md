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
  Late observations need retrospective replay. Never carry state across a
  change of identity draw, calibration, authority, study or model revision.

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
The forward update uses constant working memory. These are algorithmic bounds.
Independent runtime profiling, blinded comparisons against fitted linear and
switching baselines, and host-level permission and replay tests remain open.
