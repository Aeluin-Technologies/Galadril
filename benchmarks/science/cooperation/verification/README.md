# Private T1 grading gate

`receipt.verify` accepts only the three-observation synthetic profile from
[the Rust peer](../../../../platform/amarth/tests/population/pair.rs).
The grader must independently rebuild each ordered request from the
authorized frame, parse canonical JSON receipts strictly and enforce its
full 24-booking roster. The binary checker also accepts smaller batches
for regression tests. Run `//benchmarks/science/cooperation/verification:receipt_test`
on BuildBuddy.

Use the verified empirical frequency of states 000 and 001 for the index
and receipt link. Each occurrence has mass 1/128. Use the sum of the first
two exact probabilities only for the exhaustive control. Reject any other
reported score before using outcomes. The conditional marginal in the
archive integrates within-sweep information and can differ from both.

The [pinned LI report](https://github.com/Aeluin-Technologies/LI-ESKG/blob/9be667c1c9b7663b34c7314ae267b2d8c70d5bf2/crates/li-core/src/population.rs#L135-L202)
stores unnormalized log weights separately. For the registered prior and
ordered 01, 02, 12 odds a, b, c, the five target weights are 2abc, a, b, c
and 1. Check every sampled log weight and exhaustive log ratio against that
law to an absolute tolerance of 1e-12. Preserve the full draw order.

Both conditional tails must be positive, normal binary64 numbers. The
[pinned solver](https://github.com/Aeluin-Technologies/LI-ESKG/blob/9be667c1c9b7663b34c7314ae267b2d8c70d5bf2/crates/li-inference/src/population.rs#L74-L96)
requires each chain's total mass to differ from 128 by at most 1e-10 times
that mass. With two chains each contributes at least (1 − 1e-10)/2 of the
pooled mass. If their conditional estimates differ by d, the upper estimate
is at least d and the lower estimate's complement is at least d.
Consequently both pooled tails are at least d times the smaller chain share.
The gate compares the reported maximum gap with the largest feasible bound
across the three pairs, allowing 1e-14 for floating-point roundoff.

## Frozen bytes

The public [smoke execution](https://app.buildbuddy.io/invocation/a6fceb9c-dffc-4bd7-9825-71ea47090a3a)
supplies `smoke.b64`. Decode Base64 then zlib to recover the first two
AL frames in `wires.bin` at byte range [4, 8925). The test pins the
uncompressed digest. The first body fixes three constant sections by
SHA-256, with zero-based half-open offsets.

| Bytes | Contents |
| --- | --- |
| [171, 414) | GOL definition and review binding |
| [959, 1198) | Empty assignments, model, background, chains, burn and draws |
| [1208, 1370) | Solver ceilings, assumptions, population, provider and pair count |

The last section follows a variable-length seed. Its offset above applies
only to the first example. Any upstream format or constant change requires
a new review. The checker reads dynamic fields sequentially, including the
seed and all scoped addresses, without searching for marker substrings.

The caller still needs a separately sealed exchange and its authorization.
The checker compares the revision digest bytes, without independently
issuing approval or reproducing the sampler's hidden sweeps. It checks
conditional summaries against the archive, verifies their complements
and bounds the reported chain gap. These checks cannot establish sampler
convergence, calibration, causal validity or resistance to a coordinated
rewrite of the archive and all trusted inputs.
