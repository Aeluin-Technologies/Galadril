# ESKG reference core

This is the isolated Rust reference model for the [ESKG knowledge plan](../../../docs/src/architecture/eskg-research/plan.md).
The original implementation and property suites come from Galadril
`cc684152964415aeb8924b44cdfed551f1d2e031` (core tree
`5394abe1dfc9b1a679ed736b436b5cf8f488713e`).
No transport, permission service, persistent writer, statistical engine or
semantic compiler is linked. The Cargo and Bazel libraries have no dependencies.

## Use and trust boundary

* The owner authenticates the tenant and injectively maps owner system,
  installation, workspace and collection to the issuer. All opaque names
  use a bounded UTF-8 profile (1–256 bytes with no controls or surrounding
  whitespace). A definition reference pins the full immutable GOL binding
  and proof manifest with the owner. Never accept a symbol name as a pin.
* Pass a complete claim and independently established minimum profile to
  `bind`. The GOL port must check every declaration, deployed capability,
  address, unit and support obligation at the requested cut. The kernel
  checks structural correspondence and retains all original terms.
  Comparison uses the owner's canonical handles. Opposite reports do not
  imply a verified deduction. No proof chain or custody bound is extended.
* `History` stores private metadata from genesis. Write only after the
  owner binds the immutable payload and obligations to each reference.
  At most 4,096 edits and 4,096 parent links are accepted per batch,
  independently of a claim's 4,096 occurrence, source and competitor limits
  per collection. These reference limits do not change host or GOL limits.
  The caller must bound storage, byte sizes and queues before allocation.
  The reference service clock is aligned UTC microseconds. The owner keeps
  original clock and conversion evidence. Unsupported clock mappings and
  uncertain extents need rejection upstream.
* `admit` scans private metadata under a trusted live host port. Only
  permitted heads consume the visible row quota. `Snapshot::new` is an
  alternate structural constructor for already admitted arrays. Neither
  API authenticates a caller. The host must bind each projection frontier
  to one complete snapshot, including its selector membership revisions.
  `changes_to` compares consecutive visible generations as ordered sets.
  Batch equality includes both private recording cuts for retry validation.
  The host must authenticate the complete manifest at each cut. An equal
  visible delta alone cannot substitute for a batch identity.
  The kernel cannot detect a fabricated input history. The host must check live
  rights and serialize releases with revocation independently.
* `History::apply` models exclusive serialization. A durable owner must
  commit head comparisons, allocations, custody, idempotency, invalidation
  and publication intent in one transaction. Historical selection cannot
  override current authorization. No compaction or recovery is implemented.

The [structural checkpoint profile](Checkpoint.md) limits each replay to
16 rows including the shared anchor. The independent current prefix still
rejects row 17. Structural verification cannot replace a Gateway receipt.

## Checks and limitations

Run `//platform/eskg/core:core_test` through the repository's BuildBuddy
configuration. The deterministic tests include all 256 length-four point
update histories over four instants, 256 pairs of four-line membership
subsets and 3,025 pairs of extents over a small common clock. Split coverage
is checked by counting membership at every instant in a small universe.
Paired histories use 0 through 16 hidden installations with the same local
key. They exercise a fixture admission port without testing production
isolation, timing or release fences.

On BuildBuddy run `bazel test --config=ci --nocache_test_results --test_output=all //platform/eskg/core:revision_verus_test`.
This manual target runs in an isolated Ubuntu 24.04 VM with network access
to fetch [the pinned toolchain](https://github.com/Aeluin-Technologies/GOL/blob/e27d955f0ba812b97ff6047ca79a2f8abc5fe3ac/.github/workflows/verify.yml#L149-L176).
The [runner](proofs/runner.sh) verifies the archive digests for rustup and
Verus 0.2026.10.04.426d8b0. It relies on rustup for Rust 1.98.1 components.
The [gate](proofs/verify.sh) checks the [revision harness](proofs/revision.rs)
with `--no-cheating` and requires the verifier to reject an exclusive recording
cut in a temporary copy. A missing verifier or compile failure fails the gate.

The six production predicates and five step lemmas cover predecessor checks,
two-row replacement, split extension, checkpoint progress and custody.
An additional reference search calls the production `recorded_by` predicate
on a strictly ordered line with arbitrary gaps. It proves that the prefix
contains exactly those rows recorded by the pinned cut. Two lemmas apply
to *any* search satisfying this partition contract.

- Between a replacement and the next commit on that line, only the replacement
  can match. A tombstone or a correction outside the phenomenon filter
  returns no row, even when an earlier row matched.
- Appending rows after that cut preserves the selected position or absence
  if all earlier commits and their filter results are immutable.

[History](src/domain/revision.rs) uses Rust's `partition_point` followed by
`last` and a filter. [Journal](src/domain/journal.rs) also checks publication.
The proof models the filter by one Boolean per row. It trusts the library
partition contract, the mapping from rows to filter results, exact identity,
valid initialized prefixes and atomic storage. It does not verify Rust
collections, clock authentication, host authorization or a distributed
execution. Reusing the same wall time after another publication can change
the cut. Pin the position.

A direct Rust mutation check altered ten conditions one at a time in
temporary copies. The initial tests missed revision reuse, tenant checks
and a missing terminal split segment. Regression vectors now detect all
three as well as recording-cut inclusivity, exclusive time ends, interior
gaps, stale predecessors, inverted admission, swapped exact targets and
suppressed projection changes. This is a targeted negative control only.
Formal mutation gates, fuzzing, coverage and performance qualification
require independent evidence.
