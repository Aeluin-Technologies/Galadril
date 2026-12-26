# Private integer selection contracts

This library checks one strict, direct, lossless integer calculation under
the [selection authority contract](../../../docs/science/eskg/ESKG-Selection-Authority.md).
It imports the workspace's pinned GOL authorization feature. It has no
engine, service or persistent policy dependency.

## Trusted boundary

The host constructs one owner attempt for one immutable, already isolated
selection. It authenticates actor, delegation, workload, release artifacts,
installation, workspace, ledger, precise purpose, operation version,
destination, profile, selection-specific partition, cut and policy. Every
opaque pin must resolve injectively in that context. The manifest pin
includes the exact query or study, all mandatory controls including empty
selectors, prior state, dependencies, randomness and temporal predicate.
A separate read permission never establishes membership. Exclude optional
ineligible proposals before building the roster and before charging visible
work. No raw-corpus cut belongs in public outputs or tie breaking.

The owner must establish the exact ordered roster independently of the
request and verify the binding of every proposed value and role to its
canonical bytes, authenticated GOL identity and revision. Each position
is a distinct occurrence. The owner rejects duplicate semantic slots,
conflicting aliases, unknown roots, missing coauthors, incompatible clocks,
unsupported mappings and multi-hop routes. A payload must encode the
complete directed site or study use with every ordinal and control. Both
ordinary equality and the owner's canonical comparison must pass. Only
the owner's immutable roster reaches the engine, decisions and fence.
Interior mutation, side-effecting equality and untrusted plugins in this
address space are unsupported.

For each site the owner independently checks live read, export, import,
transformation, influence, target endorsement and private handoff rights.
A decision must bind the entire context, site and subject with its authority,
revision, validity interval, revocation domain, route and ceiling. No
reverse or transitive grant is inferred. The host resolves all port
definitions against immutable source, import, deployment and verification
evidence. The GOL purposes for this profile are `Ranking` and `Cohort`.
Labels include the complete ambient and branch dependencies. Static GOL
compatibility and integer bounds do not certify arbitrary graph mappings.

## Resource and effect assumptions

The host first reserves the operation, bounds all encoded input and nested
allocations and rejects retries, pages, children and independent effects.
The kernel caps the batch at 65,536 sites and 196,608 combined writer,
affected-owner and root references. It intersects limits conservatively
over the entire operation and never normalizes raw weights to infer a
stability guarantee. Integer sums and occurrence counts are checked.

Per-writer accounting uses exact principals. The host must additionally
bound any coalition or aliases. Row and target quotas use GOL identities.
Engines must also meter normalized endpoints when multiple identities map
to one row or target. The common selected count charges ranking candidates.
The cohort engine separately checks selected study rows. Engines must
enforce runtime work, elapsed time, draws, iterations, hops, comparisons,
calls and their own lower ceilings. Every overrun must reject the entire
calculation without truncating the roster.

A trusted callback stages private results only. The owner is consumed on
all paths. A failed write check, callback refusal or unwind cannot retry
within this calculation. The host journal must burn the reservation
including on unwind, isolate authorization work, fence acceptance against
all revocations and reject any later reuse of the operation. A new owner
instance alone cannot provide these guarantees. No external release,
write, dispatcher or authorization receipt is implemented here.

## Checks

The Bazel targets are `:scalar_test` and `:contracts_test`. The latter
uses the test-only `:fixtures` library. Its synthetic owner assumes
structural equality of its engine payloads, uses deterministic placeholder
identities and supplies no authentication, durable accounting or actual
revocation fence. The negative control with identity-only equality uses
a separate owner and a complete endpoint comparison.
