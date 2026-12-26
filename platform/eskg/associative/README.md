# Native admitted associative retrieval

This is a private Rust kernel for the [retrieval profile](../../../docs/science/eskg/ESKG-Retrieval.md).
It does not replace or call the upstream HippoRAG 2 reference at
`d5c8329422e0a0b834a15874545cb6a74b4f9b26`, the extracted control or hosted
Scribe. Preserve their separate labels, fallback behavior and hosted bounds
of 256 passages and 1,024 links. No interoperability or quality result for
those arms follows from native tests.

## Host contract

Supply a complete, currently authorized D1 snapshot after head selection and
time filtering. Pin the operation, credential scope, source and model versions,
tokenization, aligned clock, numeric environment and configuration. Include
all selector revisions, even for empty sets. Admit directed links, occurrence
ordinals, evidence and signals together before enrollment. Endpoint membership
alone cannot authorize a link between two accessible endpoints. A model trained
on denied inputs, hidden IDF or globally pruned seeds violate this precondition.
Include control dependencies and discarded candidates in the private manifest.

Retain the complete manifest when amending an index. Authorize the prior
generation before touching it. Rebuild cold on rights or profile changes.
Keep results private through the host's common release fence, discard the
entire result on cancellation or revocation and check every further effect.
There is no release port, persistent storage, external model, timing guarantee
or fallback inside this crate.

## Native profile

* Index holds borrowed immutable passage segments, per-term postings and
  lengths. Advance consumes one previous generation and checks the exact
  D1 change batch before amending postings. Snapshot comparison scans both
  complete cuts. Exact Euclidean and BM25 scans return raw units separately.
* Host-issued links remain directional. Canonical reduction sorts by source,
  relation, evidence and occurrence ordinal. Every recall rebuilds row totals
  and walks from cold seeds. No incremental walk or stale score reuse.
  Per-step work is linear in admitted vertices plus links. Preparation and
  final ordering also incur sorting and tree lookup costs. The work bound
  charges every residual test. Reconstructing the accepted final trace costs
  at most one extra linear pass. Memory is linear in admitted items.
* Seed and fusion channels use one active ranked list per signal kind.
  Ascending metric distance and descending relevance use exact address ties.
  Absence never implies zero distance. The binary64 solver labels tolerance
  empirical and supports explicit approximate output or abstention. Only
  the final iterate's contributions are retained. The time witness tests an
  already supplied path for simultaneity on one clock.
* The test oracle uses integer determinants for all 512 three-node unit-weight
  directed graphs with restart 3/20 and seed zero. Component error must be below
  2e-12. The two-cycle finite control compares bits for steps 0 through 31.
  The paired hidden-hub test uses synthetic admission. It cannot qualify RLS,
  active revocations, cross-service fences, timing, or cache isolation.

## Verification

Run the owning target `//platform/eskg/associative:associative_test` through
BuildBuddy. Run `verus --no-cheating --crate-type lib proofs/associative.rs`
from this directory with version 0.2026.10.04.426d8b0. The scalar guards
check resolved index bounds and budget subtraction. The exact mass identity
assumes normalized rows and a common integer denominator. Verus does not
verify the input adapter, address map construction or floating-point solver.
