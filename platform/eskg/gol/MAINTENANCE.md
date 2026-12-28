# Verified component maintenance

One component is a dependency-closed, finite GOL program inside a single
tenant and visibility domain. The host checks both historical and present
authority before selecting inputs. It also checks the mapping, program
digest, signed occurrence bodies, source scope, interval, control inputs
and independent prefix custody. No cross-component recursion, missing
partition, uncontrolled effect or negation by absence is supported.

1. Admit one complete cut. Only explicitly mapped assertions and relations
   enter the program. Observations provide evidence. A hypothesis cannot
   serve as a logical premise, even indirectly through an intermediate
   report or one alternative in a seeded cycle. The adapter checks every
   premise path from mapped claims before solving or verifying a replay.
   A separately justified decision can retain a candidate as a competitor,
   contest or control. Those dependencies still affect explanations and
   revocation. The host must authenticate the roles and independent evidence.
   Replacing a premise label alone cannot establish independence.
   Group by signed atom, retaining every occurrence and proof. When all
   referenced objects are journaled at a single point, call
   [check_history](src/maintenance/state.rs) against that published position.
   External identities require equivalent issuer checks. A standalone
   snapshot cannot detect reuse across an intervening empty generation.
2. Use GOL reference inference at genesis or after an archive or dictionary
   change. A different dictionary invalidates old local atom numbers.
   Reauthorize every mapping before rebinding. Otherwise use GOL's
   checked deletion and rederivation algorithm on the adjacent snapshot.
   Explicit opposing evidence occupies a distinct signed atom.
3. [Compute changes](src/maintenance/transition.rs) from old and new
   occurrences, proof uses and enabled rule bodies. Follow both reverse
   graphs, including cycles. Changed raw obligations conservatively
   invalidate this whole domain, even an empty result. Direct issuance,
   new evidence for a surviving tuple and another valid derivation can all
   require a witness refresh with no signed membership delta.
4. [Explain](src/maintenance/lineage.rs) a signed goal using the inverse
   head and issued fact indexes. Supply the authenticated cut commitment
   with the atom number. Resolve each issuer with `occurrences` and every
   rule in the same verified model. Follow all bodies and retain recursive back
   edges. Traverse the union of original witnesses with one shared budget.
   The answer includes activity, proof, observation and source occurrences.
   The slice alone cannot authorize an answer. Retain the complete cut,
   including the selector, absent matches and other control dependencies.
5. [Frame](src/maintenance/frame.rs) private occurrence, proof, activity
   and ordered input records with explicit tags, big-endian lengths and
   integers. The GOL snapshot commitment covers the host evidence pin,
   scope and all framed inputs. GOLE replay must check the same program and
   independently supplied cut. A receipt also retains the complete enabled
   grounding set and ordered dependency postings.
6. The [PostgreSQL adapter](../postgres/README.md) binds that material to
   the exact command and the host's intent under a live permit. Commit
   positions determine reproducible visibility. Logical timestamps sampled
   before commit do not certify what a concurrent client could have seen
   at an arbitrary wall-clock instant. Never expose a raw receipt or use it
   as a permission for delivery.

GOL checks saturation over the entire admitted program. Preparation also
scans that component's claims and proof occurrences. It does not scan other
domains. Partitioning must preserve all data, controls and absent matches.
An uncertain boundary requires a larger complete authorized component or a
refusal. The current bounds are 4,096 claims, 16,384 proof units, 1 MiB
per framed manifest, GOL's own ground limits and 1,024 persisted postings.
The [reference and replay tests](../../../benchmarks/eskg/reasoning/README.md)
exercise these contracts on small finite graphs. They establish no
large-scale certified reasoning or production revocation guarantee.

## Measured choice within one dictionary

[Calibration](src/maintenance/cost.rs) times two complete private transitions
on the same admitted input. It checks all four delta sets, the obligation
flag, canonical proof, input, output and reverse postings. Reject any
disagreement. Validation, index preparation, verified inference, framing and
delta computation are inside each timer. Input cloning, policy, source
acquisition, publication and timing analysis are separate costs.

Keep the normal revision path unless every pair favors a fresh computation
across at least three observations of each order with equal counts. This
conservative rule guards against a single favorable run. It provides no
statistical guarantee. Both choices use the same successor checks, retain
the dictionary and compute exact deltas. A changed definition still retires
the entire namespace. No failure can trigger an alternate solver.

Supply an authenticated environment key covering the measured host
configuration, authorized population and policy epoch at creation, sampling
and dispatch. ESKG checks that key, tenant, domain, collection, archive,
program, both control commitments, old and new occurrence and proof counts, retained
claims and prior grounding count. Similar counts need not imply similar
topology. Discard stale profiles, especially after revocation. Never expose
the observations, chosen path or private timings. Calibrating on every live
edit would be more expensive than either path. The synthetic exercise in
[history.rs](../../../benchmarks/eskg/reasoning/history.rs) verifies decisions
and equivalent answers. Its samples do not set a production threshold.
