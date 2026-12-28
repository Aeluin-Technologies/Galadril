# Coverage of conditional exposure tables

This retrospective development protocol reuses all three exposed
[triad profiles](TRIADS.md), their original 100 environments each,
24 independent bookings per environment, the frozen classifier, GOL
authorization fixture, LI inference and exact exchange digests from the
[verification study](CHECK_RESULTS.md). The full true assignment appeared
in 193 of the 300 archived panels of 128 draws. No tuning, replacement of
these draws, new holdout, parameter update, automatic fusion or production
use follows from this analysis.

## Scientific question

At the same **number of distinct conditional tables**, does ranking by
exact fitted mass improve coverage of the actual 24-bit assignment against
the sampled set? Maximizing fitted mass is a computational property. The
private truth may lie outside even a high-mass set when linkage scores
are poorly calibrated. Report both properties separately.

Use the original LI five-state joint law per booking. Collapse 000 and
001 into one exposed class and 010, 011 and 012 into its complement.
This projection is sufficient only for the registered binary exposure.
Keep the full original partitions and all multiplicities in the source
archive. Never sample edges independently within a booking. Independence
across bookings is a design assumption conditional on one fixed artifact.
Shared latent identities, estimated common parameters or copied fields
would invalidate this product. Enforce unique observation aliases and
the registered categorical domains across the complete incoming synthetic
roster. Distinct aliases cannot establish genuine independence. The
trusted generator owns the disjoint streams.

Reuse the Rust LI solver and its comparison against the closed form.
For each booking convert the five returned positive binary64 masses to
a common power-of-two denominator, sum by exposure and divide by their
combined mass to remove binary64 normalization drift only. Refuse sums
outside absolute tolerance 1e-12. Preserve relative weights with integer
products. Break equal mass ties by ascending mask with the first booking
as least significant bit. Keep at most 128 prefixes at each step. An
excluded prefix has 128 predecessors that remain ahead when extended by
the same suffix. This follows from positive independent suffix weights
and the preservation of mask order. It costs O(24 × 128 log 128)
comparisons instead of enumerating all 16,777,216 masks. Exhaustive small
cases, repeated draws, exact ties and malformed laws are required controls.

## Frozen comparison

1. Reconstruct the 128 original assignments in order from complete
   state codes. Count each distinct vector once for set coverage and
   preserve all draws in the archived stream.
2. If the sampled set contains k unique tables, take the first k ranked
   masks for the paired comparison. Also retain a 128-distinct-mask
   control. The latter can spend more on downstream fitting.
3. Before opening the grader, freeze both alternatives and the original
   set with booking pins, exact missing masses and stream fingerprints.
   No causal responses, assignment truths or profile labels enter ranking.
4. For each profile report the original, matched and 128-slot fractions
   containing the true assignment. Report paired differences against the
   original with 10,000 paired environment bootstrap draws and central 95%
   intervals from the existing comparison routine. Use a separate public
   development tape named support-v1, profile, bootstrap. Preserve all
   lost and gained hits, the mean omitted mass and the Brier score of
   predicted set membership using the retained model mass. Report timing
   for projection, transfer and worker resources. A missing stream,
   incorrect digest or incomplete environment invalidates the run.
5. These comparisons are exploratory and per profile. No simultaneous
   claim, causal effect, calibration guarantee, or live authority is
   established. Reusing the exact solver in this matched comparison
   charges both arms for that solver. No end-to-end speedup follows.

[Steorts, Hall and Fienberg](https://proceedings.mlr.press/v33/steorts14.html)
motivate propagating joint linkage uncertainty.
[Cartesian product selection](https://pmc.ncbi.nlm.nih.gov/articles/PMC8093990/)
provides a more general setting for ranked combinations. Here the binary
alphabet and small fixed budget permit direct prefix retention. The
[LI partition contract](https://github.com/Aeluin-Technologies/LI-ESKG/blob/9be667c1c9b7663b34c7314ae267b2d8c70d5bf2/crates/li-inference/PARTITIONS.md)
separates numerical exhaustiveness from calibration. Missing mass is
conditional on that fitted law, including in the damaged profiles.
