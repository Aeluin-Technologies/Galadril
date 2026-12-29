# How much of the apparent LI gain depends on the retained worlds?

**The observed replication gain of AGEL over AGE in capped loss changes
from +.00647 to −.00777 when averaged over idealized Gibbs streams.**
Against A the corresponding gains remain positive, +.03067 and +.01644.
Source review retains a benefit in all three cohorts.
The [original prospective result](DECISION_RESULTS.md) remains a failed
primary with positive secondary source-review results. Nothing is enabled.

The [diagnostic plan](FINITE.md) was signed at
`6aa1eb0cc5ca2a9b9364ea500043afed712ca6cf` after disclosure and before
this calculation. We held the 500 assignment vectors, comparison scores
and observed outcomes fixed. No new sample or permutation draw was made.
The unit is still one environment. The two older cohorts also passed the
[separate-linkage replay](SEPARATION_RESULTS.md). The single prospective
replication was not replayed.

## What the three columns measure

The comparator AGE uses a nine-feature classifier with aligned fields
and historical source selection. AGEL changes the score model and
partition handling. Within AGEL, the exhaustive column uses the
five-state marginal, the idealized column averages the finite hard
decisions over hypothetical streams, and the observed column uses the
actual 128 recorded worlds. The last two columns decompose the change
between exhaustive and observed. Positive means less capped squared
error, including one for every refusal.

| AGE loss minus AGEL loss | Exhaustive | Idealized | Observed | Idealized − exhaustive | Observed − idealized |
|---|---:|---:|---:|---:|---:|
| Development, 100 | +.00587 | −.00560 | −.00786 | −.01146 | −.00226 |
| Validation, 200 | −.03346 | −.04447 | −.04669 | −.01101 | −.00223 |
| Replication, 200 | +.00281 | −.00777 | +.00647 | −.01058 | +.01424 |

The positive replication residual exceeds the entire recorded gain.
Its largest within-profile value is +.03421 on the 45 stale-source
panels. AGEL versus AGE changes there from +.01240 observed to −.02181
under idealization. A residual describes these particular calculations.
It cannot distinguish a favorable realization from a discrepancy between
the idealized and deterministic streams.

The loss increase from the finite approximation is present even though
the frequency mean agrees with the exact marginal to 2.23e-16 on all
508 distinct inputs. Sampling variance adds .000238, .000266 and .000244
to the respective expected AGEL Brier scores. The decision threshold
also turns a small score change into a different grouping or an entire
panel refusal. Expected AGEL tie counts are 1.74, 5.05 and 3.89.
Observed counts were 2, 4 and 1. Expected no-overlap counts are
10.48, 32.12 and 15.54, compared with 10, 34 and 15 observed.
A tie takes precedence. The lower overlap penalty on some ambiguous
panels can coexist with poor measurement.

## Attribution and interactions

The following contrasts are descriptive. Positive entries indicate
lower loss. Main effects average across the other two factors.
Interactions take successive differences, averaging over untouched
factors. E uses a synthetic-authority journal. G and E measure use of
the supplied facts. In the separate identical-use controls they have
zero effect by construction. L here compares whole pipelines. The
analytic and exhaustive calculations at fixed odds yield the same
classification, so the results do not identify a superior solver.

| Loss contrast | Development idealized | Validation idealized | Replication idealized | Replication observed | Original paired 95% interval, replication |
|---|---:|---:|---:|---:|---:|
| G | +.01910 | +.01840 | +.01566 | +.01769 | [−.00410, +.04079] |
| E | −.01522 | −.02078 | +.00854 | +.01279 | [−.01272, +.03976] |
| L | −.00755 | −.03737 | −.01076 | −.00431 | [−.02129, +.01250] |
| G × E | −.00126 | −.01515 | −.01550 | −.01247 | [−.03433, +.00888] |
| G × L | −.00520 | −.00932 | +.00338 | +.00743 | [−.01135, +.02638] |
| E × L | +.00918 | −.01188 | −.00338 | +.00511 | [−.01953, +.02945] |
| G × E × L | −.00013 | +.01398 | +.01198 | +.01805 | [−.00599, +.04643] |
| AGEL versus A | −.00370 | −.03625 | +.01644 | +.03067 | [−.00772, +.06976] |

All displayed intervals are from the observed registered computation.
There is no new uncertainty interval for the idealization. In replication
the E × L interaction also changes sign on correct-direction detection,
from +1.439 percentage points observed to −.121 points idealized.
A positive third difference can coexist with a worse complete system
than A, as in validation. No positive synergy is established.

With G and L present, the historical choice lowers idealized replication
loss on the 35 stable panels from .20442 to .13829. On the 45 stale
panels it increases loss from .23788 to .30919. Challenging that choice
before opening responses reduces the latter to .16354. The same
direction appears without L. These are source quality reversals.
Neither the date nor a change in causal mechanism was inferred.

## Scientific decisions and harms

| Nonzero panels | AGE → reviewed | AGEL → reviewed, exhaustive | AGEL → reviewed, idealized | AGEL → reviewed, observed |
|---|---:|---:|---:|---:|
| Development, 64 | 28 → 32 | 27 → 31 | 26.38 → 30.44 | 25 → 30 |
| Validation, 138 | 45 → 62 | 46 → 62 | 44.95 → 61.24 | 45 → 62 |
| Replication, 139 | 58 → 76 | 59 → 77 | 58.57 → 76.19 | 62 → 78 |

Entries are correct-direction detections, including unsupported
panels in the denominator. The fractional counts are expectations.
In replication the advantage after the same review is .19 expected
detections over AGE and two observed, with adjusted p = 1 for the
observed difference. With review, idealized LI loss exceeds reviewed
flat loss by .00042, .03673 and .00393 respectively. The review benefit
cannot be credited to a new causal estimator.

The two original pipelines each added one net false rejection on 36
development nulls and two on 62 validation nulls after review. Each
exchanged one null rejection for another on the 61 replication nulls.
No wrong-direction detection occurred in the observed eight arms.
The idealization still admits a small wrong-direction probability.
The [prospective harm bounds](DECISION_RESULTS.md) still apply.

## Independent numerical checks

At LI-ESKG `9be667c1c9b7663b34c7314ae267b2d8c70d5bf2`,
`crates/li-inference/src/population.rs` and
`population/kernel.rs` implement the dense per-site sampler used by
the [population adapter](../../../platform/amarth/tests/population/pair.rs).
The [triad control](../../../platform/amarth/tests/population/triad.rs)
checks exhaustive weights and exports every saved partition. The first
chain starts with three singletons and the other with a uniformly
chosen pair. Each sweep shuffles all three sites without replacement. Conditional on the other
two records the site update renormalizes the compatible partitions.
The calculation followed both starts, 32 burn sweeps, then 64
end-of-sweep snapshots each. The two chains use one deterministic
stream per request. Idealized independent uniform choices are a
sensitivity assumption. The procedure averages hard decisions over
stream variation. It does not propagate a posterior through Amarth.

* An independent probability generating function calculation on two
  Fourier grids checked all 129 count masses per law. The largest
  absolute difference against forward propagation was 5.09e-14.
  Roundoff can erase tiny Fourier coefficients. Forward masses were
  used for the integration.
* Each supported assignment has the product of its booking masses.
  For each partial assignment any remaining suffix extends larger
  partial products as well. This permits keeping the largest products
  without full expansion. No more than 196 supported terms were needed
  on any table. Omitted supported mass never exceeded 9.97e-11.
  Ties and empty groups were counted separately. No retained subset
  was renormalized. A separate summation using two half-lists and
  prefix moments, without truncation, matched all 2,500 losses within
  6.90e-11. The maximum excursion outside the computed mass bound
  was 7.98e-14 or less from numerical differences.
* Independent integer-tail counts reproduced 5,162 distinct
  panel-mask combinations, including every sign and tie boundary.
  All 10,853 retained products and 10,000 rows were checked. Raw
  rounding excursions above one in 26 products and 10 event masses
  were preserved, at most 4.45e-16. Decimal recomputation verified
  360 summaries and 1,080 contrasts within 5e-15.
* The hypothetical calculations assume a successful empirical contrast
  on eligible tables. No new provider execution, reclassification of
  old refusals, calibration sample or stronger safety guarantee follows.

| Reproducibility artifact | SHA-256 |
|---|---|
| Forward calculation | `52e0c43ee1a49c89c0bc7b5a1fcc902024f424262b4e0c0aa5f73d80c9d37b7f` |
| Panel records | `1b9b06ec91f3cd2e786bf4527412f8426db0cf5cd4dc3507c5e4a60cb45f333e` |
| Summaries | `1b54f61bf926bbca536b45e594c3f439a3324b740a126c71e38e9d414b1c217f` |
| Contrasts | `7552fc6d39cb4343707c4736571e45d7b9a87935c51db9b456e2efa7a121a6a1` |
