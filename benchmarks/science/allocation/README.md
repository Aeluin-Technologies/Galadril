# Allocation custodian

This package implements the primary synthetic cohort in the
[split-register design](../../../docs/src/science/amarth/split-allocation.md).
Run `//benchmarks/science/allocation:generator_test` for development checks.
The package includes no execution of validation or test families by default.

## Data boundary

The custodian owns `generate(key, split, index)`, which returns a trial with
a visible panel and separate grading evidence. Give an isolated worker only
the panel under its admitted profile. The target `:panel` depends on neither
the generator nor the grader. Only the selected, pre-outcome comparison
records may reach the linker. The process holding the key, truth, profile,
effect, collider and allocation must be inaccessible to the worker. Bazel
dependency boundaries alone cannot enforce that separation. Commit the
private key's digest and freeze all decisions before evaluation. Keep the
key private through output sealing. A digest alone establishes no authority.

HMAC-SHA256 derives streams with independent length-prefixed ASCII components
(four-byte big-endian lengths). The namespace is `split-allocation/v1`,
followed by family, split, decimal environment index, replicate zero and
stream-specific names. Every index denotes an independent environment.
Each stream seeds a separate Python Random instance. SHA-256 commitments
cover ordered compact finite JSON arrays prefixed by `split-allocation/v1`
and a zero byte, with separate panel, truth and trial domains. Freeze the
Python runtime, math library, hardware and source revision for exact replay.

## Generating law

Every environment independently draws a layout, a collider, which source is
initially less accurate, and an effect in {−1, 0, 1}, all uniformly, on
separate streams. The five quality profiles are also equiprobable. The
entries below give probabilities of corruption before accidental equality,
with the same random source permutation applied to both columns.

| Private profile | Historical pair | Current pair |
|---|---|---|
| stable | .10, .55 | .10, .55 |
| stale | .10, .55 | .55, .10 |
| comparable | .25, .25 | .25, .25 |
| near_exact | .01, .01 | .01, .01 |
| ambiguous | .10, .55 | 1, 1 |

Each source supplies a birth-code disagreement count on 32 disjoint
historical verified matches. Past measurements use independent subjects
and streams. Equal stable and stale weights intentionally remove the
expected source-selection advantage of history alone under a symmetric
decision rule. Preserve both strata even if the primary result is null.
In the ambiguous profile each receipt bundle is an independent redraw.
Even a correctly interpreted layout cannot recover identity from these
fields. A method can still guess by chance.

Each environment has 24 independent bookings. Before shuffling, the
index is occupant zero. A fair coin allocates one receipt to the index
or the other entrant. The administrative bridge copies the index,
copies the recipient or denotes a third person with equal probability.
Thus partition patterns 000, 001, 010, 011, 012 have probabilities
(2, 1, 1, 1, 1) / 6. Triad edges 01, 02, 12 use disjoint pre-allocation
field bundles conditional on that partition and environment. Each person
has independently uniform cohort, region and birth codes from alphabets
of size 8, 16 and 32. Receipts include an independent issue code from
32 values. Layout zero preserves birth then issue. Layout one swaps them.
Each edge has a separate opaque alias per source. Both source alternatives
observe the same latent people and reuse the same intake fields. Combining
them as independent likelihoods would double count evidence. Source quality
is fixed within an environment. The working classifier receives no latent
quality parameter and its scores are not certified population probabilities.

| Split | Error mechanism | Baseline response function |
|---|---|---|
| development | Independently redraw each damaged field, allowing accidental agreement | R / 4 |
| validation | Independently shift each damaged code one step in either direction, modulo its alphabet | abs(R) / 4 |
| test | Replace a damaged bundle as a unit with three fresh independent donor codes | tanh(R / 3) |

All splits use the complete-redraw rule in ambiguous environments. In the
test family a single corruption switch couples the three field errors.
This challenges the working independent-field model without reusing any
person across edges. All main profiles have complete receipts and legal
codes. Missing values require a separate refusal study.

Independent standard Gaussian P, Q, eM, eR and eY define M = P + eM
plus Q for collider M, then R = M + eR plus Q for collider R. The control
outcome is the split-specific function of R plus eY. The treated outcome
adds the fixed environmental effect to that same control outcome. Keep
the baseline data out of linkage. The development-only intake control adds
232 independent subjects under the same baseline law to the original 24.
They supply no linked rows or outcomes to the primary study.

## Grading limits

After sealing all decisions, use `oracle_contrast` to validate alignment,
paired outcomes and realized assignment against the original recipient.
No overlap gives no oracle sample contrast. Keep those environments.
`grade` uses the structural effect, charging min(1, squared error), with
one for missing or nonfinite answers. The harness must separately count
failures, abstentions, linkage errors and unsupported claims.

This generates one post-change cohort plus independent historical audit
counts. Longer histories, revision settlement, missingness, unobserved
selection, transport, policy transitions and real-service authority require
separate experiments. A sign change across independent environments cannot
establish detection of a within-environment regime change.
