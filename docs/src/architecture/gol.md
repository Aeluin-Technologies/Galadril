# GOL in Galadril

[The GOL project](https://github.com/Aeluin-Technologies/GOL/blob/0e58f1990c6cb1f289719c079a64e4af8ea34a43/README.md) maintains the [language specification](https://github.com/Aeluin-Technologies/GOL/blob/0e58f1990c6cb1f289719c079a64e4af8ea34a43/docs/specification.md),
compiler, authorization kernel, verified archive reader and projection SDK.
The historical Rust name `galadril-ontology` remains stable.

[Registry](gol-registry.md) owns tenant source revisions, immutable publication
pins and activation. [Studio](gol-dashboard.md) submits sources and renders
projections. Gateway verifies current authority, input provenance, receipts
and [instance permissions](gol-instance-authorization.md). Vision consumes
authorized data through [worker leases](gol-runtime-effects.md). Intake uses
the [Bronze binding](../../../services/intake/bindings/README.md).
Business ontologies and deployment policies remain here.

## Updating the dependency

Select one qualified, signed GOL revision. Update the full commit in
`Cargo.toml`, `platform/ontology/pyproject.toml` and
`build/modules/core.MODULE.bazel`. Refresh the archive SHA-256 from the same
revision. Regenerate Cargo, uv and Bazel locks, then inspect the resolved
crate graph and both SDK sources. Cargo and Bazel must link one copy of each
Rust crate. Python imports the external `gol` types via the host adapter.
The JVM process probe comes from the same archive.

Run Registry publication and remote reads, Gateway receipts and denials,
Vision projections, Intake interop, dashboard and plugin contract tests on
BuildBuddy. Verify the GOLC fixture and Verus results in the upstream CI
before advancing the pin. A dependency upgrade never migrates stored source,
generation, actor or authority pins implicitly.

## Extraction evidence

- The [signed GOL v0.1.0 tag](https://github.com/Aeluin-Technologies/GOL/tree/v0.1.0)
  points to `0e58f1990c6cb1f289719c079a64e4af8ea34a43`. The
  [migration attestation](https://github.com/Aeluin-Technologies/GOL/blob/0e58f1990c6cb1f289719c079a64e4af8ea34a43/migration/attestation.md)
  identifies the 40 mapped commits from Galadril `ab7fc0fb2`. Original commit
  signatures do not survive history filtering.
- [GOL verification](https://github.com/Aeluin-Technologies/GOL/actions/runs/51447659072)
  passed all 13 jobs. Verus verified 13 obligations with no errors. The
  production kernel, proof and FlatBuffers schema match the baseline exactly.
  The Rust test run passed 141 tests including doctests, then 12 explicitly
  selected integration tests. The IFC mutation job caught 30 changes, with
  one unbuildable mutant. Fuzz runs are bounded smoke checks.
- The [archive regression](https://github.com/Aeluin-Technologies/GOL/blob/0e58f1990c6cb1f289719c079a64e4af8ea34a43/rust/tests/archive.rs)
  checks the pre-extraction fixture's whole-file SHA-256
  `f1bb67d6b0ce58966f048214aecf3f6e978ddfc407e390162733e498a7d8ef4f`
  and independently supplied GOLC header pin. This comparison covers one
  deterministic fixture. The authorization tests cover denials, disclosure
  and provenance separately.
- [Consumer validation](https://app.buildbuddy.io/invocation/ae4aaade-5e32-4a2f-93dd-4abd08ea3b0c)
  passed 19 targets including Registry remote publication, Gateway receipts,
  plugin boundaries, Studio contracts, Python runtime projections, Vision
  and the Kotlin process probe. Two targets used cached results.
- The upstream coverage artifact identifies the exact revision and source
  digests. Its LCOV SHA-256 is
  `39ded58358fb8f561e8a1c30e5f82a5f1d5729bb37fdafcceae00fabbd30fb60`.
  It reports 8,999 of 12,281 executable lines across the two Rust source
  trees, including generated wire code. Crapper reported 47 of 805 functions
  above 30. CI annotates these findings. The strict CRAP threshold is not
  met. The dependency audit retained four maintenance warnings.
