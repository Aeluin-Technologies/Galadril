# Synthetic ground-MAG oracle

This comparison implements the finite perspective and support portion of the
[relational discovery plan](../../../../docs/science/amarth/Amarth-Discovery.md#relational-profile).
It is a reference for small synthetic examples, separate from PC-Stable.
It does not implement full [RelFCI](https://proceedings.mlr.press/v286/negro25a.html),
the abstract ground graph, schema-wide dependency orientation or empirical
testing on one network. The oracle can be used to challenge a future learner
without supplying it with reference labels.

## Admissible experiment

Use D1 to ground one complete, fixed, bipartite relationship with explicit
cardinalities, one observed static attribute per entity, two to four
coordinates including isolates, and a one-hop dependency bound. No hidden
memberships or inferred joins qualify. The generating DAG may contain
unobserved attributes outside the measured roster. Assert Markov, faithfulness,
acyclicity, a valid exact synthetic oracle, no selection and no latent
descendant of another latent. D1 checks role, scope, occurrence, domain and
cardinality consistency. Only the host can attest the full authorized roster,
hop bound, observation cut and scientific premises. The host must bind these
to the protocol and recheck them in GroundOracle. Independent units and causal
sufficiency from the PC request are unnecessary for this synthetic profile.

Grounding direction describes role traversal only. A path is keyed by its
starting occurrence, first relationship, optional intermediate and second
relationship, and end occurrence. Ground variables shared by several paths
are the same observation. No path increases sample size. Isolates participate
in every eligible CI test. Their relationship role cannot be recovered from
the absence of incident paths. Recompute from a newly admitted grounding on
every change, with no cross-run cache. Return only a private proposal.
Release requires a separate host fence.

## Invariants and finite proof argument

1. D1 supplies distinct relationship occurrences and no self-pair. Enumerating
   each link from each endpoint produces the complete one-hop set. Extending
   through the opposite role excluding the first occurrence and starting
   vertex produces exactly the simple two-hop paths. A repeated support key
   fails the invocation. This is bridge burning at this hop bound.
2. For every unordered observed pair the subset iterator enumerates all
   conditioning sets excluding the endpoints. Under the declared faithful
   maximal ancestral graph model, absence is equivalent to at least one such
   separator. Each pair is tested once per set independent of path count.
   A surviving pair outside the admitted path universe fails the comparison.
3. Without selection the only MAG edge types are the two directed orders and
   the bidirected pair. Base-three enumeration covers their Cartesian product
   once. D1 rejects invalid or nonmaximal assignments. Each remaining graph
   must agree on every CI query via its checked signature. A differing query
   suffices to discard that candidate. An empty equivalence set is a conflict.
4. After the first compatible graph the accumulator holds its marks. On each
   subsequent graph an unequal endpoint becomes a circle. A circle remains
   a circle because no concrete assignment has one. Induction therefore
   gives the common marks of all admitted graphs. Each path reads the same
   canonical pair in traversal order. Separated pairs keep all path receipts
   with absent marks. No deletion transfers to another ground pair of the
   same schema type. A failed bound or authorization check yields no result.

This is a proof argument and executable finite comparison, without a Verus
proof. For four vertices there are at most 24 CI queries, 16 ordered paths
on a simple bipartite skeleton, 729 candidate graphs and 17,496 signature
lookups. The per-candidate D1 ceiling is 100,000 work units. Caller limits on
path count, graph assignments, signature lookups, CI tests, conditioning
depth and checkpoints can only reduce the work. The wrapper rechecks study
and grounding before each assignment and at final handoff. The host still
owns cancellation inside any blocking CI implementation.

## Reproducible local measurement

Revision f305db4a, macOS 26.6.2 arm64, rustc 1.98.1, direct optimized
builds of D1 and this test crate with `rustc -O --edition 2024`. Run the
following test with `--exact --test-threads=1` in a fresh process for every
trial. Use the same admitted synthetic study and all 64 DAGs with a fixed
topological order on the four-coordinate complete bipartite relationship
skeleton. All CI calls, D1 validation and correctness assertions are included.

`tests::relational::compare_all_four_coordinate_forward_dags_to_independent_source`

The first invocation took 359.73 ms. In 30 subsequent processes the median
was 24.63 ms, nearest-rank p95 was 33.94 ms and maximum was 35.79 ms.
The 1,920 subsequent cases took 765.09 ms in total, about 2,510 cases/s.
Child CPU over all 31 runs was 0.623 s user and 0.070 s system. Peak child
RSS was 2,801,664 bytes using macOS getrusage. These host measurements
include process startup and vary with host caching. They do not measure
an in-process warm service, contention, production scale or remote execution.
The owning Bazel target is `//platform/amarth/native/discovery:discovery_test`.
