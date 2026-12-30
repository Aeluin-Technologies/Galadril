# GOL in Galadril

[The GOL project](https://github.com/Aeluin-Technologies/GOL/blob/615ddd2f99bf76baa701cb89a7366b8d6f3de1ff/README.md) maintains the [language specification](https://github.com/Aeluin-Technologies/GOL/blob/615ddd2f99bf76baa701cb89a7366b8d6f3de1ff/docs/specification.md),
compiler, authorization kernel, verified archive reader and projection SDK.
The historical Rust name `galadril-ontology` remains stable.
The host pins [revision 615ddd2](https://github.com/Aeluin-Technologies/GOL/commit/615ddd2f99bf76baa701cb89a7366b8d6f3de1ff)
for the [scalar scientific composition profile](https://github.com/Aeluin-Technologies/GOL/blob/615ddd2f99bf76baa701cb89a7366b8d6f3de1ff/docs/scientific.md).
The crate still reports 0.3.0. Use the commit and archive digest for identity.
Read the [proof boundary](https://github.com/Aeluin-Technologies/GOL/blob/615ddd2f99bf76baa701cb89a7366b8d6f3de1ff/docs/scientific-proofs.md)
alongside [Registry admission](../../../platform/registry/README.md).
The compiler checks the effective contributions. Host admission, execution
of an approved numerical implementation and empirical acceptance are distinct.
The [SDK](../../../platform/plugin_sdk/README.md#scientific-proposals) exposes
scoped selection. [Vision](../../../platform/vision/execution_adapter/README.md)
qualifies a worker protocol and [Amarth](../../../platform/amarth/COOPERATION.md)
retains alternatives and proposes bounded follow-ups.
See [flow proofs](https://github.com/Aeluin-Technologies/GOL/blob/615ddd2f99bf76baa701cb89a7366b8d6f3de1ff/docs/proof-model.md)
and [command recovery](gol-command-invariants.md). The extraction evidence
below covers the earlier 0.1.1 release.

The 0.3.0 compiler retains the 0.2.1 propagation of local nominal and owned attribute floors.
Follow the [Registry upgrade procedure](gol-runtime-effects.md#registry-upgrade)
before activating a reader. Gateway shares immutable definition decoders
for the first 64 tenant and ontology pairs in a process. Each active pin
can retain up to 256 KiB of authority input and 128 route payloads of at
most 4 KiB each. The 48 MiB aggregate input bound excludes parsed objects,
in-flight readers of retired pins and the existing range cache. The other
stores use cold decoding. Every read still verifies the pin and bytes.
Permissions, computed labels and authorization decisions stay outside this
cache.

The native [GOLC v2 profiles](https://github.com/Aeluin-Technologies/GOL/blob/615ddd2f99bf76baa701cb89a7366b8d6f3de1ff/docs/knowledge-archive.md)
bind typed schemas, finite rules and action-level composition plans. Published
v1 archives retain their interpretation. Recompile sources and rebind deployments
under the [new authority](gol-runtime-effects.md#registry-upgrade). See the
[Registry composition checks](../../../platform/registry/KNOWLEDGE.md) and
[Vision projection boundary](../../../platform/vision/rust/GOL_PROJECTIONS.md).
A checked proof does not grant authority to read a record or execute an effect.

The upstream v0.2.1 suite verified 34 IFC obligations. Its coverage artifact
matches all 126 listed files. LCOV SHA-256 is
`a4de0c29513da65c4546d5bd70c40033203cd422164c1a4f60a1928250231602`.
There were 44 scores above 30 among 841 functions. The strict workspace
CRAP goal remains open. The IFC mutation job caught 41 mutants and could
not compile one. No mutant survived or timed out.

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

- The [signed GOL v0.1.1 tag](https://github.com/Aeluin-Technologies/GOL/tree/v0.1.1)
  points to `924829f5bc0c554be6751de0d3348c666c0bbaeb`. The
  [migration attestation](https://github.com/Aeluin-Technologies/GOL/blob/924829f5bc0c554be6751de0d3348c666c0bbaeb/migration/attestation.md)
  identifies the 40 mapped commits from Galadril `ab7fc0fb2`. Original commit
  signatures do not survive history filtering.
- [GOL verification](https://github.com/Aeluin-Technologies/GOL/actions/runs/51456603023)
  passed all 13 jobs. Verus verified 13 obligations with no errors. The
  production kernel, proof and FlatBuffers schema match the baseline exactly.
  The Rust test run passed 141 tests including doctests, then 12 explicitly
  selected integration tests. The IFC mutation job caught 30 changes, with
  one unbuildable mutant. Fuzz runs are bounded smoke checks.
- The [archive regression](https://github.com/Aeluin-Technologies/GOL/blob/924829f5bc0c554be6751de0d3348c666c0bbaeb/rust/tests/archive.rs)
  checks the pre-extraction fixture's whole-file SHA-256
  `f1bb67d6b0ce58966f048214aecf3f6e978ddfc407e390162733e498a7d8ef4f`
  and independently supplied GOLC header pin. This comparison covers one
  deterministic fixture. The authorization tests cover denials, disclosure
  and provenance separately.
- [Consumer validation](https://app.buildbuddy.io/invocation/82944b11-cd94-4232-be87-8ebe2d76d6af)
  passed 23 targets including Registry remote publication, Gateway receipts,
  plugin boundaries, Studio contracts, Python runtime projections, Vision
  and the Kotlin process probe. Five targets used cached results.
- The upstream coverage artifact identifies the exact revision and source
  digests. Its LCOV SHA-256 is
  `f0deff5818c2f71216935b6b2199704b5e29db56b3d992fc5656a2f33aaa8896`.
  It reports 8,999 of 12,281 executable lines across the two Rust source
  trees, including generated wire code. Crapper reported 47 of 805 functions
  above 30. CI annotates these findings. The strict CRAP threshold is not
  met. The dependency audit retained four maintenance warnings.
