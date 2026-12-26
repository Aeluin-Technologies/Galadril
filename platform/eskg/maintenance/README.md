# ESKG maintenance kernel

This private in-memory profile implements the D3 slice of the
[maintenance contract](../../../docs/science/eskg/ESKG-Incremental-Reasoning.md).
It depends only on D1. A host must admit complete data and control manifests
before constructing a cut. It must revalidate historical rights, approved
predicates, output slots, solver profiles and prior contributions through
`Owner::readmit`. A changed authority scope requires dropping old state and
building a freshly admitted cut. No call grants permission to publish.

## Transition

1. Build an index from the complete incoming influences and versioned
   subscriptions. Include empty reads and every competitor. Each subscription
   selects one issuer and kind, optionally intersecting a known phenomenon
   extent. Use a whole partition for predicates lacking exact support and
   let the owner refine them. Schedule expiry and moving windows as explicit
   edits or new subscription revisions.
2. Use `Cut::new` for closed endpoints. For a recall result, pass its
   influences and a separately admitted exact run through `Cut::with_runs`.
   Staged runs are sinks and never enter the source snapshot. Run changes
   are propagated through incoming edge differences.
3. Build from a checkpoint with `Projection::build`. Apply one complete
   successor with `Projection::apply`. D1 derives a sealed batch by line.
   Each line has at most one current occurrence. Subtract old memberships,
   initialize new reads over surviving heads and add successor memberships.
   Count occurrences separately even when their content agrees.
4. Traverse reverse postings in both generations, including derived
   membership edges. A changed input group dirties the consumer even if a
   different group survives. Reject return paths containing execution or
   ancestry edges. A reached probabilistic or causal dependency requires a
   cold solve. Other locality requires complete influence tracking. The
   owner must decline unsupported recursion or unproved reuse.
5. Recheck authority after planning and before invoking the owner. During
   local repair, call `Work::input_changes` once for each dirty consumer.
   Apply withdrawals before additions, keeping every unchanged input.
   Changes distinguish kind, group, site and occurrence as well as both
   references. A cold evaluation sees only additions to the empty manifest.
   Solver owners decide how to recheck the resulting alternatives.
6. The owner evaluates and independently verifies private results. An
   exclusive borrow installs the generation only after final readmission and
   cancellation checks. Identical retries of the latest key return the plan.
   Older spent keys conflict. The host must persist the retry journal across
   reconstruction and reconcile unknown external outcomes before replay.

The optional [grouped support profile](SUPPORTS.md) records its owner
contract, proof assumptions and paired revision measurements.

## Cost and limits

D1 compares complete ordered snapshots. D3 validates both endpoints of each
new edge, examines incoming sets for changes, copies the previous selector
counts and builds new reverse postings. This is a linear input scan with
ordered-map costs. The queue visits each reached vertex once. Scientific
reevaluation and membership adjustments are selective. Comparing predicates
is linear within an issuer and kind. Adding a selector scans previous rows.
An owner may need to recompute the entire projection.

One traversal of all dirty consumers performs two ordered set differences
per consumer and borrows the admitted edges. The sets are disjoint by
consumer. The total number of yielded changes cannot exceed the sum of
the two explicit influence counts. Repeated traversals cost additional
owner work. The host must budget its own materialization and solver calls.

The reference profile admits 65,536 entries per collection of records,
explicit edges plus subscriptions, derived membership links, staged sinks
and spent operation keys. Each build or update permits at most 1,048,576
predicate comparisons across all phases. Each comparison checks cancellation
and debits the budget before testing membership. These are refusal limits,
not measured capacity estimates. Input allocation, owner work and storage
need separate host quotas.

## Evidence boundary

The `maintenance_test` target includes exhaustive 4,096 pairs of three-node
directed graphs and 4,096 pairs of two-line membership states. The latter
compare incremental maintenance to both cold reconstruction and direct
counts. Another 1,024 transitions vary support identity one field at a time
and in combination. A fan-out test replaces 8,192 inputs and checks that
the following unchanged cut emits zero edits. The sibling `tests:replay_test`
uses the native associative index and recall after correction and withdrawal.
After the last passage disappears, all three empty reads remain mandatory.
Further tests cover diamond alternatives, a cycle losing its last
external root, lost acknowledgments, cancellation, stale completions,
cross-tenant identities and a denied subscription. The owners are test
fixtures. Actual GOL support checking, live policy enforcement, durable
checkpoint authentication and release fencing remain host obligations.

Run the scalar and abstract Verus checks independently.

```sh
verus --crate-type=lib src/domain/invariants.rs
verus --crate-type=lib proofs/reachability.rs
```

The first checks the production nonwrapping frontier and count arithmetic.
The second proves path coverage assuming closed reverse postings,
half-open window coverage for a witnessed membership and exact restoration
of a successor set by withdrawal and insertion. It does not verify
Rust collection internals, manifest completeness or the work queue.
