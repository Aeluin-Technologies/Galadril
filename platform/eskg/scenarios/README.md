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

## Persisted control

`//platform/eskg/postgres:workflows_test` consumes the same 100 verified
histories. Each case uses a separate domain of one synthetic tenant. The
producer signs its own GOL snapshot. The test passes the program, pin,
active assertion occurrences and structural proofs to the private
maintenance component. The component also binds the domain and provenance
manifest. Its independent certificate therefore has a different scope.
The test compares membership of the disagreement atom and each contributing
assertion to the producer expectation.

For both generations, record first, recompute and activate, then retry
activation with the same candidate. The second generation starts from the
recovered first one. Compare the incremental result with full computation,
including ordered postings and certificate bytes. Close the publishing
connection after all cases. On a new connection, refuse each historical
and current denial separately, then read both receipts and reconstruct
each certificate against the retained input. Seventy current generations
still establish disagreement. Thirty must return no such explanation.

The test authority holds the original approved command and the controller
retains the independent inputs and expected receipt. Recovery from the
database alone is outside this contract. The crash schedules and the
ten-tenant policy controls are separate experiments. No external producer,
user session or deployment is changed.
