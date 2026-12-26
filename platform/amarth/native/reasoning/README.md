# Matched confirmation profile

The native `challenge` call evaluates a frozen family of scalar predictions
on complete independent matched blocks in two prespecified environments.
The host supplies already authorized observations and fits. Scoring labels,
generators, answer graphs and calibration keys stay with the
[private scorer](../../../../benchmarks/science/amarth_eval/README.md).
The Rust crate depends on graph, discovery, latent and inference. These
dependencies run in one direction. No upstream crate imports the scorer.

## Follow-up decisions

The private review functions accept one upstream result at a time. The
caller independently resolves all expected inputs. Each follow-up borrows
the original evidence, so it preserves ambiguity and conflict information.

* Discovery compares the entire request, including the unordered variable
  universe. A partial candidate still needs independent confirmation.
  The host must bind and authorize a fresh roster before confirmation.
* A latent explanation requires the original ordered motif, mechanism and
  evidence. An observational proposal preserves the reviewed plan pin.
  Indistinguishable rivals yield an abstention under the searched scope.
  Randomization requires separate design review and grants no effect.
* A verified marginal result requires equality of the complete query.
  An obstruction remains nonidentifiable. A verified functional requires
  a separate support check. Incomplete work, failed replay and missing
  samples cannot serve as evidence of structural nonidentification.

## Interpretation

Freeze the target, training and tuning units, candidate sets, availability
times, matching, family, common scale, measurement costs, and design power
before opening confirmation outcomes. Within each fit, the four two-sided
sign tests use reference and challenge residuals, their paired change, and
the paired change in absolute error. Positive change means challenge minus
reference. An untied sign must be a fair independent coin under the relevant
null, conditional on training, matching and tie status. No independence
between tests is needed. A shift in either calibration or measurement can
break a null without any structural change.

Each nested pair differing by a single measured predictor also tests the
decrease in summed absolute loss per block. Compare otherwise identical
training and fitting protocols. For m fits the Bonferroni factor is
4m + m(m−1)/2 even if some pairs are incomparable. The exact binomial tail
is evaluated in binary64. A rejection at 0.05 challenges the corresponding
null. Underpowered means at least one test cannot reject even for unanimous
untied signs. Other non-rejections remain unresolved. Neither outcome
validates equivalence, causal invariance, parent recovery or identification.

An improvement calls for a fresh baseline-stratified check when available.
Otherwise choose the lowest declared acquisition cost with a stable enum
tie break. Requests preserve the predecessor. No observation is executed
and no edge or hidden state is created. The binary-factor sensitivity
envelope is a separate additive bias scenario. It does not consume labels
or issue a point estimate.

## Limits and host obligations

At most 32 fits, 128 predictors per fit, 65,536 training units per fit and
512 matched blocks are accepted. For m models, n matched blocks, t training
units and p predictors, ordered indexing costs O(m(t log t + n log n +
p log p)) plus graph lookup. Nested comparisons take O(m²(n + p log p))
time. Auxiliary storage is O(t + mn + mp + m²). The caller must bind the
manifest to all observations, premises, fit revisions and training lineage.
Keys alone cannot prove membership, sampling assumptions or availability.
A continuation check can discard the private result. It cannot authorize
publication. Live admission, fencing, isolation, provenance and any
successor study remain host responsibilities.
