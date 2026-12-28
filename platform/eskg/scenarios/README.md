# Controlled producer histories

Run `//platform/eskg/scenarios:producer_test` in the remote qualification
workflow. Case numbers 0–99 are assigned in row-major order by
[the test](producer_test.rs). A SHA-256 seed binds the fixed test namespace,
case number and publication. Only the producer doubles use these public
deterministic signing keys. No service is contacted.

The ten changes are delayed evidence, partial correction, withdrawal,
opposition, earlier expiry, rule change, ontology publication, model version,
proposed merge and proposed split. Each is paired with ten provenance shapes.
Distinct normalized initial proofs and edit batches are required. The core
keeps the original source and both proposed identities. No identity or causal
effect is established. The sole certified predicate is disagreement at instant
7. Every report has a checked GOL contribution with a model-local revision
and an explicit predecessor for a replacement. A full GOL history fold at 7
must reproduce the exact active revisions by sign before deduction. A new
model gets a new statement history. This does not claim semantic equivalence
between model versions.

The private authority checks historical and current obligations over the
journal and both generations of explanations. Denial of the old source must
block either generation. Denial of the new source must also block a new empty
answer caused by a withdrawal, opposition or expiry. Unrelated hidden material
must have no such effect. A fixture manifest binds the entire correction batch.
External authority, artifact custody, complete business-level GOL evidence,
distributed revocation and database recovery require separate checks.
