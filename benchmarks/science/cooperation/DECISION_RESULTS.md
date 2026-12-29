# Which decisions changed on the frozen panels?

The [decision audit](DECISIONS.md) was signed at
`4f6fed7c1a3ec9aeae5f30180be93739dd49a47c` **after** the original
cohorts had been disclosed. It measures the opportunity to detect an
effect in the correct direction with each sealed grouping. It does
not alter the [primary point-estimation losses](RESULTS.md), assign
causal status to a reconstructed exposure, or change any provider.

## Exposed cohorts

Two readers independently computed the inclusive permutation tail and
its denominator from the archived binary64 response values. One counted
both extreme tails using sorted half sums and two monotone cursors. The
other subtracted the open central interval by binary search. Both count
positions with equal outcomes separately. No normal approximation, draw,
replacement outcome or refit was used. Of 9,600 slots, 8,223 had a
conditional answer, 1,314 lacked overlap and 63 had a tie. Every status,
numerator, denominator and sign agreed. The tables contained no provider
failure that could select for particular outcomes. The full row file
has SHA-256 `a1e5c79d3271f4cd73e95d7e01ded32fba32c34922f4600a821277e08e26e752`.

An independent join to the grading files reproduced the 1,536 rate
summaries, 30 paired comparisons and 42 factorial effects. Both arms
of each comparison include every eligible panel. A refusal contributes
no detection and remains a refusal. The null hypothesis requires zero
individual effects in this simulator and exchangeability of outcomes
within each panel. The procedure does not test a weak average-effect
null under heterogeneity.

| Policy | Development correct / 64 | Null rejections / 36 | Validation correct / 138 | Null rejections / 62 |
|---|---:|---:|---:|---:|
| A | 23 | 1 | 40 | 3 |
| AG | 27 | 2 | 50 | 2 |
| AE | 23 | 2 | 37 | 4 |
| AL | 19 | 1 | 46 | 4 |
| AGE, matched flat | 28 | 2 | 45 | 1 |
| AGL | 23 | 1 | 51 | 2 |
| AEL | 21 | 2 | 42 | 4 |
| AGEL | 25 | 2 | 45 | 1 |
| Flat with source review | 32 | 3 | 62 | 3 |
| LI with source review | 30 | 3 | 62 | 3 |

* In validation the two historical methods both found 45 effects.
  Three detections were unique to each. AGEL answered 112 of the 138
  nonzero panels and AGE answered 123. A comparison restricted to
  supported estimates would use different denominators.
* Source review added 18 and removed one correct detection for AGE. It
  added 17 and removed none for AGEL. Both gained 12.32 percentage
  points with Holm-adjusted two-sided p-values .002213 and .000458
  respectively. The two reviewed policies exchanged one detection each.
* All 17 net gains in each pipeline came from the stale profile,
  where detections rose from 6 to 23 among 31 nonzero panels. Both
  pipelines also added two false rejections among its 11 true nulls.
  Across all profiles the null rejection frequency went from 1/62
  to 3/62. The latter has a two-sided exact 95% interval of 1.01% to
  13.50%. The paired null change is inconclusive. The corresponding
  development gains of four and five detections did not clear Holm.
* Under complete redraw neither reviewed method detected a single
  validation effect among 36 alternatives. Both can still incur an
  accidental rejection. Outcomes remain exchangeable under the
  alternative when averaging over the independent hidden assignment.
* No wrong-direction rejection occurred. With 138 alternatives a zero
  count still gives a 2.64% upper endpoint per policy at two-sided
  95% confidence. Shared panels cannot be counted 32 times.

G's mean correct-detection gain was +6.64 points in development and
+4.71 in validation. E went from +1.95 to −3.26 points, L from −5.08
to +2.17. No positive interaction had a descriptive interval wholly
above zero in both cohorts. These effects concern use of information
and complete pipelines. Source review benefited both approaches.
Only the [separate prospective replication](REPLICATION.md) evaluates
these statements on fresh panels under the same validation law.

## Prospective replication

The [replication plan](REPLICATION.md) at
`99a5dc71015bbc7e2d5b6997e79e0438ec18ae1f` preceded the seed release
at `39507aaf72cc7ccd32fda1c171d55dcf8086c700`. The
[single fresh run](https://app.buildbuddy.io/invocation/87c66d24-4d3a-4579-bfce-66ce45c18c1a)
used signed assembly `65740320cccaa3c4db557b681c9619f237d19006`,
tree `aaaf0c982ce9d1a3cf266d4477b0834887178709`. The existing validation
law produced 139 nonzero effects and 61 nulls. All counts and tests in this replication
exclude the earlier panels. Training data and fitted surfaces stay fixed.
The later descriptive decomposition compares the two validation series.
There was no selection of profiles, seed or outcomes. The donor family remains closed.

**The primary failed.** Matched loss minus AGEL loss was +0.00647
[−0.01477, +0.02612]. The one-sided Bernstein lower bound was
−0.10810 against the required +0.02. The full arm's improvement over A
was +0.03067 [−0.00772, +0.06976]. Both intervals include zero. The
direction of the mean matched difference changed from the earlier
negative validation, without establishing an advantage.

| Policy | Loss | Answered / 200 | Brier | False links | Missed links | Correct / 139 | Null rejections / 61 |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | .29181 | 183 | .13514 | 54 | 742 | 55 | 1 |
| AG | .26709 | 185 | .10422 | 53 | 534 | 60 | 1 |
| AE | .27083 | 187 | .14562 | 56 | 811 | 53 | 2 |
| AL | .29788 | 178 | .12618 | 35 | 722 | 56 | 1 |
| AGE | .26761 | 186 | .11405 | 60 | 585 | 58 | 2 |
| AGL | .27476 | 179 | .10174 | 38 | 559 | 61 | 1 |
| AEL | .28082 | 182 | .13785 | 38 | 796 | 55 | 2 |
| AGEL | .26114 | 184 | .11108 | 37 | 612 | 62 | 2 |
| Flat with source review | .23718 | 187 | .06993 | 53 | 322 | 76 | 2 |
| LI with source review | .23383 | 184 | .06886 | 34 | 329 | 78 | 2 |

### A specific improvement in scientific decisions

**Both source-review comparisons passed the separate secondary rule.**
The challenge rechecks the historical preference against current
agreement before any outcome is available. It uses no private quality
labels. The point estimates below count a correct-direction rejection
per eligible alternative. Each point estimate must reach at least five
percentage points. A separate exact test against zero difference must
pass Holm across 15 tests. These p-values do not test the five-point margin.

| Source review | Added | Removed | Gain, percentage points | Descriptive 95% interval | Adjusted p |
|---|---:|---:|---:|---:|---:|
| Flat | 18 | 0 | +12.95 | +7.91 to +18.71 | .000114 |
| LI | 17 | 1 | +11.51 | +5.76 to +17.27 | .002029 |

The gain in capped loss was +0.03042 [0.00567, 0.05660] for flat
and +0.02731 [0.00445, 0.05126] for LI. After the same challenge,
the gain from the LI pipeline over flat was +0.00335
[−0.01183, 0.01656] on loss. Its two net additional correct
detections (three added and one removed) give +1.44 percentage
points [−1.44, +4.32] and adjusted p = 1. The source review
benefit therefore cannot be assigned to the collective solver.

The challenge switched 45 of 45 stale panels, three of 55 comparable
panels and one of 23 ambiguous panels. In the 32 nonzero stale
environments correct detections went from 4 to 22 for flat and from
5 to 21 for LI. These are all the net additional detections. No other
profile gained net detections. Stable history still helped at fixed
field roles. For the 35 stable panels the AG to AGE and AGL to AGEL
loss gains were +0.05353 and +0.09798. On the 45 stale panels they
became −0.06928 and −0.05447. This is a measurement-quality change.
Neither a change date nor a change in the causal mechanism was inferred.

The correct-detection main effects for G, E and L were +3.96, −0.72
and +1.44 points respectively. All seven factorial intervals for that
outcome include zero. At fixed aligned source and treatment model,
replacing HGB by the direct logistic rule cost 0.01243 in loss.
The joint evidence and working prior together regained 0.01524. The
analytic and exhaustive implementations agreed. The 128 draws added
0.00365 of benefit in this realization. Their earlier deficit remains
in the record. None of these steps changes causal identification.

### Which decisions were sensitive to the linkage step?

The following is post-disclosure accounting for the fresh cohort.
It reuses the same 139 alternatives and 61 nulls. Counts across steps
can include the same panel more than once. We compared the frozen
assignment for each booking with its simulated truth only after grading.
Each of these six transitions changed correct detections exclusively
on panels where both policies already supported an estimate. This
property does not hold for every contrast or cohort.

| Step | Correct detections added / lost | Assignment errors on added panels, before → after | On lost panels |
|---|---:|---:|---:|
| AGE to direct pair logistic | 4 / 9 | 11 → 7 | 11 → 27 |
| Direct to analytic joint model | 9 / 3 | 24 → 9 | 12 → 15 |
| Analytic joint model to exhaustive LI | 0 / 0 | — | — |
| Exhaustive LI to 128 retained draws | 3 / 0 | 10 → 10 | — |
| AGE with source review | 18 / 0 | 123 → 8 | — |
| AGEL with source review | 17 / 1 | 125 → 5 | 1 → 0 |

All source-review additions coincided with fewer assignment errors.
In contrast, sampling added three detections while decreasing errors
on panel 13, preserving the count on panel 34 and increasing it on
panel 186. On the last panel the exact grouping matched the truth.
One incorrect assignment reduced the two-sided tail from
133773/1961256 to 8495/1307504. Source review corrected that error
and removed the detection. The indices are zero-based. Both reviews
also introduced a rejection on null panel 110 and removed one on
null panel 120 despite reducing assignment errors on both.
Conditioning on changed decisions helps trace what happened. It
does not estimate the causal effect of removing a linkage error.

Independent recalculation of all 320 calibration cells confirmed the
linkage trade-off. After the same review, LI produced 19 fewer false
links, seven more explicit misses and one tie on a true link. Its
mean Brier score was .06886 against .06993 for flat. For 2,346 LI
scores below .1, the mean was .00644 while 235 links were true
(.10017). This cell alone accounts for 86.75% of the ten-bin expected
calibration error. Low reported probabilities remain unreliable here.
The two reviewed policies had Brier scores above .47 in the 23
ambiguous environments.

### Information use and provider fidelity

The eight arms share a packet digest and the same preparation.
G uses a verified layout. E reads a corrected historical audit from
a core journal with synthetic authority. L changes the model and
partition handling. It transfers one thresholded pair marginal per
booking into estimation. The simulated partition weights match the
analytic control. This design does not propagate a posterior through
causal estimation or exercise a distributed authority.

On the eight original arms, 1,464 of 1,600 slots had estimates, 129
had no overlap and seven contained a tie. Every supported Amarth
contrast agreed within 1e-9 with the direct call to the same DoWhy
provider on a supplied graph with no adjustment variables. The eight
equal-information controls apply both the layout and the audit, via
flat or typed delivery. Their non-L results match the analytic joint
model and their L results match AGEL. G and E effects and interactions
are zero by construction there. Only the finite sampling contrast
remains. Analytic loss minus sampled loss was +0.00365
[−0.00415, +0.01375]. Neither comparison
demonstrates improved identification or independent provider agreement.

### Why did the matched point estimate change sign?

This additional decomposition is **descriptive after disclosure**.
The raw difference between replication and original validation gains
is +0.05316. The number of completely ambiguous panels fell from 48 to
23. For each profile take the change in frequency times the average
of its two gains, then the change in gain times the average of its two
frequencies. These terms sum exactly to the observed change. They
give +0.00819 for profile shares and +0.04497 within profiles. The
latter includes +0.02348 for the ambiguous group and +0.01738 for
stale sources. These are accounting terms with the original denominators.
They cannot isolate the effect of profile membership or certify a gain.

Repeating the [conditional loss diagnostic](RESULTS.md) while holding
the new identity decisions and true assignments fixed gives −0.00784
against the matched control. The realized responses contribute
+0.01431, taking the observed contrast to +0.00647. Two numerical
integrations agree within 3 × 10⁻¹⁵ over 6,400 rows. The corresponding
expected source-review gains remain positive at +0.03332 for flat
and +0.03476 for LI. These calculations use the simulated response
law and grading truth. They do not change the recorded outcomes or
add environments.

### Risk and scope

Each reviewed policy added one null rejection and removed one. The
same count of 2/61 thus hides a change of affected panels. No wrong
direction was detected in the 139 alternatives. The simultaneous
one-sided bounds on added events still reach 10.01 percentage points
for null errors and 3.10 points for wrong direction. **Safety
noninferiority remains unestablished.** No new behavior is enabled.
This result applies to a known synthetic registration law and a
sharp-null diagnostic. It does not qualify drift detection, live
source arbitration or a causal provider for other laws.

### Independent custody and computational checks

The [two old replays](https://app.buildbuddy.io/invocation/100d9371-a587-4d84-a674-cfc8ad25193d)
on this tree preserved 12 byte-identical scientific artifacts per
cohort and every status, score and returned estimate after excluding
timings. They add zero independent panels. On the fresh panels the
independent rank checks matched 6,400 decisions with 5,860 supported
tables, 528 no-overlap refusals, 12 ties and no provider failure.
A second calculation verified 768 rate summaries, the 15 paired tests,
21 factorial effects and all four safety bounds.

All 500 panel projections and trial identifiers, and 72,000 source
aliases across the three series were unique. The
[Linux post-seal check](https://app.buildbuddy.io/invocation/e4f566f8-0d8a-4dac-807e-c0d6c485f56d)
on a separate verification overlay reproduced the ordered digest of
all 200 new trial fingerprints and oracle contrasts. SHA-256 was
`f13c0856a02ef6cc0ff4b2799b9ca06c4a61f8411467e171d244618ea8dad034`.
On Darwin arm64, independent regeneration matched all projections and
assignments. Only 10 complete trial fingerprints matched. There were
274 differences in the 4,800 responses with maximum absolute error
8.882 × 10⁻¹⁶. Exact numerical reproduction is platform-specific.

The pooled controller durations were 99.999, 207.703 and 150.590 s
in development, original validation and replication. Their respective
shared preparation costs of 26.809, 58.807 and 49.171 s are charged
in full to each selector. The CPU subtotals were 232.545, 370.109
and 250.091 s. Across all three runs the highest individual selector
measurements were 17.851 CPU seconds, 60.887 s elapsed and 352.47 MiB
resident. All 16,000 ordered acknowledgements matched. VM limits,
linker CPU, concurrent peak memory and standalone latency remain
incompletely measured.

| New replication artifact | SHA-256 |
|---|---|
| BuildBuddy manifest | `e71df493c77dfda6b8d2366f905c11a91115ae357fc5e33e512bbfcba2167155` |
| Grading rows | `5044b34be7575543765233a4e1fa527f1347b952be3c1e405c6155ff9e4bc7fb` |
| Decisions and integer tails | `0e3f589cfe757afa627309c61fa3241d721cc8e9a2f4d8a733ce998c2b424611` |
| Paired decisions | `1f6417e2b1d73063056f8df5e99ffdfa6dc4ba55b4f956417b8efb170635f3a4` |
| Safety bounds | `ab800462d86f865f5435b4883b7482a46aceafa2bd0b15bd25690f886930d44e` |

## Operational checks on the identical assembly

The scientific evidence above and the workspace qualification used
the same signed source and the same BuildBuddy transport diff, SHA-256
`e0b8a4c8efd59f94bf06953e4c2483014c712dfa54898388741a1a5d1f21ebb4`,
relative to main at `c345fd7f4982dc25aa1fd5205266506acf365d3b`.
The initial failing custody test and Linux verification overlay are
separate. Later reporting commits change documentation only.

The [focused controls](https://app.buildbuddy.io/invocation/d2fc6748-366e-4cf6-9c28-df563c9bdf4d)
returned 17 passes after the [initial failure](https://app.buildbuddy.io/invocation/11168021-764c-4608-a591-347a35386d84).
The [engineering checks](https://app.buildbuddy.io/invocation/fc83895d-4d91-48bf-b1b1-359e525d5043)
still reported 158 pre-existing typing errors, none on the 221 paths
in the assessed change. The earlier strict complexity gate remains open.

The [live study check](https://app.buildbuddy.io/invocation/b7835e88-e43e-4b05-b74c-a9e8d1c7d384)
passed in 1,310.19 seconds including setup and teardown. It exercised
recovery after a Gateway restart, rejected substitutions of the proof,
result and tenant, withdrew SpiceDB access and verified denial before
restoring it. The [ESKG authority and lifecycle checks](https://app.buildbuddy.io/invocation/c2942536-2408-403b-9ac7-9c11b3ec6dbc)
passed separately. Vision read the legacy study and execution journals.
ESKG v2 used a different controlled dossier. Neither result closes
the same-study authority and delivery gaps in the [operational ledger](../../../docs/src/science/amarth/ledger/cooperation.md).

The [workspace runner](https://app.buildbuddy.io/invocation/abf8c885-4655-4d87-a092-a65650ca78e9)
hit its one-hour limit. Its [Bazel child](https://app.buildbuddy.io/invocation/0cea0bf4-8ca3-4770-af86-0619dce98817)
returned 662 passing targets, one failure and 31 builds without
test results. Twenty-four supplementary jobs on the same diff covered
37 distinct labels already in the workspace. Of those, 32 passed and
five failed. Retaining every failure and counting each target once
yields **688 passes without a recorded failure and six adverse outcomes
on 694 labels**. The count includes cached results and one conflict.
The workspace did not pass. Neither comparisons on main nor additional
manual runs enter this count. Inventory SHA-256 is
`38f31084d08e85b96f6afb4fcaef27632dc063e3d667ef54ed6affc270f8f800`.

| Target | Observed limit |
|---|---|
| [GOL lifecycle](https://app.buildbuddy.io/invocation/92597ba5-ebb8-4fc8-b6d5-12ff9168d8d1) | The draft catalog again omitted the expected `law.administratif` entry. |
| [Native Intake sources](https://app.buildbuddy.io/invocation/20865531-3f9d-4f0e-abf9-9b4dc402a30f) | Resolution reported unavailability after 16 successful resolutions with six of 24 states materialized. [Unmodified main](https://app.buildbuddy.io/invocation/fde8793f-1c5a-4531-b5d3-c32fae124e59) passed. This discrepancy remains unexplained. |
| [Native Intake to Vision](https://app.buildbuddy.io/invocation/0cea0bf4-8ca3-4770-af86-0619dce98817) | Document ingestion failed in the workspace but the [supplemental batch](https://app.buildbuddy.io/invocation/75256ad7-5d7b-40a3-9931-bef8be5e977a) passed. Retain the adverse verdict. |
| [Assistant](https://app.buildbuddy.io/invocation/3c30fed9-10af-4153-8fb9-3b789985a7d2) | The required temporal links were absent. The worker returned `insufficient_temporal_support`. |
| [Empirical pipeline](https://app.buildbuddy.io/invocation/74bc69e5-f6d0-4658-92cb-1c457c2d059d) | The 24 observations and effect check completed in 615.2 seconds. A subsequent scoped reader query returned unavailability or rejection instead of an empty page. |
| [Projection](https://app.buildbuddy.io/invocation/4dd7a13d-c385-4a66-9f6f-030a95955d8f) | Pengolo generation failed after four events. |

The [empirical baseline on main](https://app.buildbuddy.io/invocation/37d6992a-6e7d-471c-b538-51bf5ab827f7)
stopped at the retail upload reservation before effect estimation.
The assembled fixture checks missing clearance, provisioning, removal
and reinstatement. The two runs reached different stages. Neither
establishes a data leak or an effective scope filter on the final
query. Both [pipeline lifecycle profiles](https://app.buildbuddy.io/invocation/4841b8cb-479c-42af-8001-11d0761ef3d1)
passed in the supplemental batch. The previous Camel trace failure
remains recorded.

### Separate document authority diagnostic

Static review found two missing prerequisites for the sales reader.
The gateway calls `read_pin` before selecting any candidate in
`services/gateway/src/application/usecases/documents/retrieval.rs`.
It needs the IFC clearance and the GOL library read contract even
when no file belongs to this user. The public field error alone
cannot identify which prerequisite failed.

A diagnostic outside this change used only disposable services and
a test overlay at tree `f2a74c389325775d1431734d9d32ca37a89e9805`.
The [first attempt](https://app.buildbuddy.io/invocation/3eb98b2a-6a2f-47cf-bba0-31c72f825d80)
failed on Scribe catalog transport before any reader intervention.
The [second attempt](https://app.buildbuddy.io/invocation/69596bc7-f9cf-414e-a4df-624e0dbb2e4b)
used the identical command and diff.
On the second attempt the estimate check completed on 24 observations
in 746.8 seconds. The owner received results on the tested files.
With neither prerequisite the reader received `REQUEST_FAILED`.
With Public clearance alone it received `DESTINATION_UNAVAILABLE`.
Adding the GOL library reads yielded zero hits, as did restoring
Public after withdrawing it. With only GOL read the field again
returned `REQUEST_FAILED`. Removing GOL access while retaining Public
restored `DESTINATION_UNAVAILABLE`. The final original-state and
owner controls passed, as did the ESKG snapshot comparison.

The reader received no file ownership or write access. The GOL read
relations also convey transfer permission on the relevant resources.
This observation separates admission from filtering in this fixture.
It does not prove which internal check rejected the earlier call.
The overlay neither changes the original six adverse verdicts nor
qualifies distributed v2 recovery or revocation in flight.

On the eight retrieval queries over 24 documents, adding ESKG references
to HippoRAG 2 changed mean recall at five from .625 to .66667.
One query improved from one third to two thirds. Seven tied. Both
modes used the graph on six queries. This is a descriptive retrieval
outcome on one corpus, with no demonstrated downstream causal benefit.
The retrieval report has SHA-256
`a567b41f0046c64079c107f1ee446c17a390750987a66c2517bb10c9972b75e5`.
