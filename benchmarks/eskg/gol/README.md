# Private GOL characterization

This deterministic synthetic workload exercises the Galadril dependency on
[GOL aebe92f9](https://github.com/Aeluin-Technologies/GOL/tree/aebe92f9320ba064c392c303b94651576a4e4e52/rust).
It needs no dataset, credentials, inference or random seed. Run with the
repository's authorized BuildBuddy configuration.

```sh
bazel test --config=ci --nocache_test_results --spawn_strategy=remote \
  --strategy=TestRunner=remote --noremote_local_fallback \
  //benchmarks/eskg/gol:baseline_test
```

The test invokes the executable's baseline function on the worker. When run
in a private Linux x86-64 worker, the binary takes no arguments and emits one
JSON line containing the fixture version, scope, status and synthetic archive
pin bytes. Failure returns a nonzero exit. Preserve the source revision, GOL pin,
worker configuration and invocation together. No timing threshold applies.

## Acceptance checks

- Parse, analyze and archive the four bundled 1.0.0 modules with mock authority
  revisions and no routes. Verify module versions, effect counts for Assess and
  Convert, byte replay and pin equality. Reject missing authorities and a wrong
  archive pin. Compilation confers no instance access.
- Round-trip the isolated [clock fixture](clocks.gol) through GOL InstanceBody
  and validate its compiler-derived fields and local invariant. Keep validity
  half-open, observation separate from production and intake no later than first
  availability. Seven signed observation probes include both i64 endpoints and
  values just beyond exact binary64 integer coverage. Observation order is
  intentionally unconstrained to test representation. Reject noncanonical
  decimal spellings, overflow, JSON numbers and early availability.
- Decode flat ObservationRecord, HistorySnapshot and EvidenceRevision records
  through GOL's own knowledge APIs. Preserve u64::MAX and microseconds as
  decimal strings. Reject invalid bases, revisions, timestamps and fractions.
  These synthetic records exercise semantic decoders directly. The effectful
  standard project cannot use local_invariants. A deployed host must obtain
  authorized, complete descriptions and owner contracts from a pinned archive,
  validate whole instances with named definitions, and resolve referenced
  objects under current rights. Only the local clock fixture uses generic
  instance validation here.
- Replay one statement with four tied recordings. At the inclusive validity
  start the expected sequence is unknown before recording, unknown with only
  hypothesis 1, supported by 2, conflicting with 3, then refuted by 3 after
  withdrawal 4 retires 2. At the exclusive end all witnesses disappear.
  Compare status and witness IDs at every cut.
- Require the manifest, control and all four rows at both read and release,
  including the retired restricted row and future contributions. Reject
  duplicate, skipped, foreign or incomplete history, denied read, revoked
  release, tenant or snapshot substitution, public sink and empty purpose list.
  Check poisoned computations after refused assessments. Host callbacks and
  commitments are synthetic. No live Cedar, SpiceDB, distributed revocation,
  publication barrier or end-to-end noninterference claim follows.

## Coverage of the proposed objects

See the [canonical proposal](../../../docs/src/architecture/eskg-research/ontology.md).
The baseline does not install a canonical package.

| Object | Characterized boundary and remaining work |
| --- | --- |
| Entity | Individual compiles. Structured Identity still needs an admitted operational mapping. |
| Observation | Measurement decoding and timing only. Unit resolution, issuer authentication and observation-to-claim links remain external. |
| Assertion | Support and refutation coexist for a model-scoped ID. Interning full propositions remains external. |
| Event | Event compiles. Occurrence precision and participant containment require host checks. |
| Relation | EventParticipation compiles. No n-ary endpoint integrity or multiplicity round trip is established. |
| Source | Synthetic issuer only. Custody and immutable object versions remain external. |
| Activity | Action effect counts only. No execution lineage or retry identity. |
| Agent | Mock actor schema only. No identity or delegation verification. |
| Evidence | GOL checks basis and contribution. External material still needs independent verification. |
| Hypothesis | Candidate 1 stays outside both truth bits. No scientific protocol is assessed. |
| DerivedKnowledge | Proof compiles. No derivation, certificate verification or maintenance is run. |
| Revision | Checked sequence and withdrawal within a bounded history. No durable cut, delayed-publication reconstruction or cross-partition transaction. |
