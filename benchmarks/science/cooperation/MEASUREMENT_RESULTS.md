# Better identity probabilities can still produce unsafe decisions

**Keep the diagnostic disabled.** Estimating reliability across bookings
improves probabilistic linkage in these exposed cohorts. It also makes
more false links than the original working law at the registered threshold.
Some newly available contrasts come from panels whose measurements are
independent of the true assignment. Two of those validation contrasts
reject in the wrong direction. The [prospective primary failure](DECISION_RESULTS.md)
stands.

## What was held constant

The [measurement plan](MEASUREMENT.md) at
`463851d42d1c36bbedf6030de7175a104acaa840` followed disclosure of all
three cohorts and preceded the new scores. This is a diagnostic on the
existing data, with no reuse of the prospective test as independent
validation of a new policy. The donor family stays closed.

For each panel, the original blind worker produced the field mapping,
historical choice and five sets of LI evidence under the original budgets.
Every fit process received the same packet with all 30 selectors, the
blind frame and the same 24 responses. None of the computations that
created a score used a response. Each selector had the same cap, decision
rule and opportunity for one Amarth fit and one direct DoWhy control when
supported. Within each of three groups of ten, dispatch rotated with panel
index. Each selector pays the entire common preparation analytically.
The point of the comparison is to vary the treatment of the same evidence.
G and E ablations ignore specified parts of the common packet. Actual CPU
and the number of fits after abstention can differ.

* **G** reads the birth field at the position specified by GOL. Without
  G the consumer uses a fixed slot. **E** uses the historical source
  with fewer errors, breaking ties in favor of the first. Without E
  the first source is used. Both facts also admit a flat implementation.
  At identical effective inputs their delivery paths previously gave
  [identical decisions](RESULTS.md). A benefit of using a fact cannot
  establish a benefit of the service that delivered it.
* Each eight-arm comparison keeps A, AG, AE and AGE on the same nine-bit
  histogram gradient boosting model (HGB). AL, AGL, AEL and AGEL use one
  specified alternative. **L** in the original comparison denotes the
  sampled LI pipeline including its measurement assumptions. In the new
  comparisons it denotes the indicated computation over the same inputs.
  An analytic five-state calculation agrees with the transported working
  law. Neither a service advantage nor improved causal reasoning can be
  inferred from an L effect.
* AGE is the primary diagnostic roster. The separate challenge chooses
  between sources on the agreement readings themselves. Its selected data
  lack a model of this selection. It is a sensitivity check outside each
  cube. There is no information flow from estimates back to LI or ESKG.

## What the estimator actually saw

Each loss is the average squared error capped at one, with unit cost for
every refusal. Positive paired gains below mean a decrease in loss or in
Brier score. Intervals are paired descriptive 95% percentile intervals over
panels, 10,000 resamples with seed 20261228. They do not control a family
of post-disclosure comparisons. Development used redraw errors. Validation
and replication used unit slips and complete redraw for the ambiguous
control. The assumed reliability model uses a common fraction of
retained information across field sizes. Unit slips instead give the same
true-match agreement probability at each size when damage is partial.
The assumed law is therefore misspecified in both later cohorts.
All denominators count panels, except linkage metrics which
count all 24 bookings per panel.

| AGE computation | Development loss / Brier | Validation loss / Brier | Replication loss / Brier |
|---|---:|---:|---:|
| Matched flat HGB | .35226 / .10546 | .34958 / .16488 | .26761 / .11405 |
| Original 128 draws | .36012 / .10298 | .39628 / .16160 | .26114 / .11108 |
| Exact original masses | .34640 / .10300 | .38304 / .16112 | .26479 / .11061 |
| Fixed reliability .8 | .34960 / .10351 | .36348 / .16157 | .25870 / .11092 |
| Independent reliability per booking | .29150 / .09055 | .30995 / .12319 | .23268 / .09333 |
| Shared reliability per panel | .26582 / .06717 | .28090 / .09454 | .23535 / .06777 |

The first step changes both the provider and measurement model.
Subsequent steps isolate sampling, changing the edge likelihood,
integrating its uncertainty and sharing the uncertain parameter. All
retain the same five-state support and prior. Only the last adjacent step
isolates sharing the measurement parameter. The fit itself remains fixed.

| Paired loss gain | Development | Validation | Replication |
|---|---:|---:|---:|
| HGB to sampled | −.00786 | −.04669 | +.00647 |
| Sampled to exact | +.01372 | +.01323 | −.00365 |
| Exact to fixed | −.00320 | +.01956 | +.00609 |
| Fixed to independent | +.05810 | +.05353 | +.02602 |
| Independent to shared | +.02568 [−.02705, .07938] | +.02905 [−.00224, .06093] | −.00267 [−.03226, .02717] |
| Exact to shared | +.08058 [.03542, .13267] | +.10214 [.05909, .14579] | +.02944 [−.00500, .06600] |
| HGB to shared | +.08644 [.04048, .13956] | +.06868 [.02974, .10784] | +.03225 [.00080, .06536] |

**The isolated sharing step** improves Brier by .02339 [.01859, .02806],
.02865 [.02410, .03356] and .02555 [.02172, .02959] respectively. All
three corresponding loss intervals include zero. On replication the six
additional responses contribute +.01230, while the 194 panels answered
by both contribute −.01497 on the same 200-panel denominator.

### Does an answer mean better information?

For exact to shared no supported panel becomes unsupported. Split the
observed loss gain by which method could answer, dividing every term by
the **full** panel count. The two middle contributions sum to the gain
up to rounding. Conditional RMSE uses each method's own support.

| Cohort | Both answered | Gain on both | Newly answered | Gain on new | Conditional RMSE before / after |
|---|---:|---:|---:|---:|---:|
| Development | 89 | .02671 | 11 | .05386 | .58483 / .56906 |
| Validation | 163 | .02115 | 37 | .08099 | .56191 / .60760 |
| Replication | 184 | .00276 | 16 | .02668 | .50125 / .55318 |

On validation, 36 of the 37 new answers came from 48 completely
ambiguous panels. On replication all 16 came from 23 such panels.
All three series had **zero** refusals under the shared model on this
roster. The result is a warning about translating posterior scores to
binary exposure. With complete redraw, chance agreement carries no
assignment evidence. The uniform prior puts no point mass on complete
redraw. Small differences around .5 can form two nonempty groups even
though the observations cannot recover the intervention. Unit refusal
cost can reward a lucky fit on those groups. Never use simulator profile
labels to decide when to abstain.

| Exact to shared | False links | Missed links | Ten-bin ECE | Correct detections | Wrong direction | False rejections |
|---|---:|---:|---:|---:|---:|---:|
| Development | 13 → 92 | 281 → 168 | .08516 → .01298 | 27 → 26 / 64 | 0 → 0 | 2 → 2 / 36 |
| Validation | 25 → 244 | 888 → 570 | .14839 → .01940 | 46 → 50 / 138 | 0 → 2 | 1 → 3 / 62 |
| Replication | 32 → 165 | 614 → 364 | .09612 → .01005 | 59 → 64 / 139 | 0 → 0 | 2 → 4 / 61 |

The false link denominators are 1,261, 2,387 and 2,426 nonlinks.
Correct detections gained / lost were 2 / 3, 6 / 2 and 8 / 3 respectively.
Both validation and replication added two null rejections and removed
none. The validation wrong directions occurred on ambiguous panels 96 and
181 (zero-based), with exact inclusive permutation tails 11121/346104
and 14555/346104. See the [sharp-null assumptions](DECISIONS.md).
With the separate challenge in replication, exact and shared each found
77 of 139 effects, with two and four null rejections respectively. The
original sampled challenge found 78 with two null rejections. Lower Brier
does not by itself warrant any of these hard decisions.

## Which interactions change the result?

Effects use the mean difference of gains over the untouched factors.
For example GL is the benefit of field alignment with L minus its benefit
without L, averaged over E. A negative interaction can mean diminishing
returns while both individual gains remain positive. No interaction in
the shared cube has an all-panel loss interval excluding zero on any
cohort. The old positive EL result in development (+.02697 for loss)
changed sign in validation (−.01164) and was small in replication
(+.00511). There is no replicated improvement to causal loss attributable
to synergy between components.

| Shared cube, paired loss gain | Development | Validation | Replication |
|---|---:|---:|---:|
| G | +.02093 | +.02725 | +.01421 |
| E | −.00886 | −.01717 | −.00271 |
| L including the measurement model | +.08249 | +.06325 | +.04103 |
| GE | −.01365 | −.01502 | −.01363 |
| GL | −.00155 | +.00840 | +.00048 |
| EL | +.02190 | −.00465 | −.02589 |
| GEL | −.02490 | +.01423 | +.01573 |

The Brier evidence is more specific. It separates using a role or
history fact from the incremental value of changing the likelihood.

| Brier gain, shared cube | Development | Validation | Replication |
|---|---:|---:|---:|
| G, all | +.02325 | +.02408 | +.02601 |
| GL, all | −.01204 [−.02020, −.00460] | −.01357 [−.01896, −.00847] | −.01046 [−.01588, −.00523] |
| E, stable history | +.05189 | +.08395 | +.05527 |
| E, reversed reliability | −.07641 | −.09412 | −.08201 |
| EL, stable history | −.02156 [−.03735, −.00748] | −.05693 [−.07808, −.03678] | −.02450 [−.03812, −.01249] |
| EL, reversed reliability | +.03841 [.01692, .06127] | +.05283 [.03598, .07071] | +.04130 [.02357, .06037] |

In replication G reduces Brier by .03124 with HGB and .02078 with shared
reliability. Both benefit from field alignment. The original sampled
cube also had negative GL on Brier (−.00599, −.00419, −.00564).
On stable replication panels, using history helps by .06752 with HGB
and .04302 with shared reliability. Under reversed reliability it costs
.10266 and .06136 respectively. A positive EL on stale panels means
**less damage from the wrong historical source**. Using that source still
hurts. In the sampled pipeline the corresponding penalties were .09364,
.11961 and .10217, close to the HGB penalties. The change is tied to the
measurement model. It is not evidence that LI alone detects stale history.
Use the separate [pre-outcome source review results](DECISION_RESULTS.md)
for evidence on selecting another source.

## Does dependence alone explain it?

Holding all 24 marginal probabilities fixed also fixes every hard choice.
Reconstructing their product removes cross-booking dependence without
changing the thresholded decisions. For fixed outcomes under the working
law, the following are averages over AGE panels. Unsupported mass is kept
outside the conditional mean and variance.

| Working-law quantity | Development | Validation | Replication |
|---|---:|---:|---:|
| Exact original unsupported mass | .02990 | .04312 | .02770 |
| Shared unsupported mass | 2.64e−8 | 4.33e−8 | 2.92e−8 |
| Marginal product unsupported mass | 1.90e−8 | 2.98e−8 | 1.60e−8 |
| Shared conditional variance | .05885 | .08723 | .05880 |
| Marginal product conditional variance | .05881 | .08698 | .05857 |
| Mean absolute change of conditional mean, shared versus product | .000414 | .000594 | .000618 |

The principal changes in these hard answers happen through new
marginals. The full distribution still matters for count support and
assignment uncertainty. This contrast dispersion is neither a confidence
interval nor an identification test. No assignment mean is scored as a
new effect estimator. A source change, revocation or reassignment would
require rechecking the **entire** coupled roster. No corrected score
inherits an original receipt or enters the operational ledger.

## Reproduction and limits

The three manual targets `//benchmarks/science/cooperation:measure_development`,
`:measure_validation` and `:measure_replication` ran on the same signed assembly
`36a76f6e14fda1a9435ee1f846adaa1aa6d7407f`, Git tree
`59a8e7ce4df243b85d094de0ab2246c6073fe907` over upstream
`c345fd7f4982dc25aa1fd5205266506acf365d3b`. The diff SHA-256 was
`5691721516fcfa583af5a667034654d5a16de5e6218ebb39d7da4f91e34b6a91`.
The measurement code on the comparison branch is
`40addeb31faffcefa50a05d98a56dbaca0eb8466`.
Use a BuildBuddy Linux runner and the original CI configuration.
Run each target separately without test result caching, with one attempt,
`--compilation_mode=fastbuild`, `--nostamp`, `--lockfile_mode=error` and
the action environment `CARGO_PROFILE_TEST_OPT_LEVEL=2`,
`CARGO_PROFILE_TEST_DEBUG_ASSERTIONS=true` and
`CARGO_PROFILE_TEST_OVERFLOW_CHECKS=true`. No local fallback.
Archive every test output including the complete serializations in
`laws.jsonl`. Check their per-line SHA-256 without the line feed against
`commitments.jsonl`. These local commitments allow checking contents.
They provide no independently timestamped proof of when the seal was made.

| BuildBuddy evidence | Artifact manifest SHA-256 | Supported / no overlap / ties |
|---|---|---:|
| [Development](https://app.buildbuddy.io/invocation/d3ce8407-f846-46aa-9c8b-154fafbb8890) | `f8419184b39bafedc35cfae3bc078217d5ffe043291b339bdaad7072bfc6e20f` | 2795 / 187 / 18 |
| [Validation](https://app.buildbuddy.io/invocation/8bdde81c-32ef-4ce6-b046-de35b29569aa) | `52686c03cd6529dd4f7cbb2fafebb39d75e158f9fee52662d1c382af5150dd6b` | 5424 / 555 / 21 |
| [Replication](https://app.buildbuddy.io/invocation/739ef4a8-0722-433c-82af-a3e803e8e482) | `d80cb0bde7e79af727c83c4ef9c89f147227c679c824332ecda21bb7c1d32123` | 5646 / 346 / 8 |

The companion evidence bundle `Galadril-mesures.zip` contains the six
tables per cohort under `audit/measure-summary/<series>/`. Use
`summary.csv` for profile, bias, conditional RMSE, errors and ties,
`calibration.csv` for all bins, `panels.csv` for individual tails,
`decisions.csv` for the sharp-null and directional breakdown,
`paired.csv` for discordant counts and `changes.csv` for paired
intervals and interactions. The corresponding `audit/measure-attribution/`
tables contain the support decomposition and moment summaries.
The independent checks and per-file digests are distributed with them.

Each BuildBuddy archive has 47 files. Independent checks opened 500 commitments,
matched 7,000 legacy provider outputs and 12,000 responses, and reconciled
all 15,000 vectors and decisions including refusals. An independent
quadrature and moment calculation agreed within 1.48e−13 for the score
checks and 3.77e−14 for propagated moments against the 1e−10 tolerance.
The second decision reader reproduced every discrete count and the
summaries to within 3e−15. No provider failure was silently dropped.
The observations are repeated measures on the same panels. These totals
measure verification work, not independent evidence of superiority.

The reference action requested eight CPUs and 32 GiB on AMD EPYC guests.
All dispatch rotations and observed caps passed. The child ceiling was
180 CPU seconds, 300 elapsed seconds and 8 GiB address space. The
original linkage worker had a 1,800 second launcher timeout. Verification
and recalibration outside it are included in common preparation.

| Seconds | Development | Validation | Replication |
|---|---:|---:|---:|
| Total controller | 188.933 | 216.296 | 275.758 |
| Common preparation | 59.932 | 64.924 | 95.131 |
| Post-fit sensitivity and trace | 2.692 | 3.955 | 5.317 |
| Charged selector median / p95 / p99 | 83.334 / 138.509 / 138.509 | 111.315 / 118.164 / 118.167 | 140.347 / 177.930 / 177.937 |

Selector percentiles are across 30 processes per cohort, each with full
shared preparation plus dispatch including waits. They exclude post-fit
traces. Timings overlap. The largest observed selector used 40.145 CPU
seconds, 82.806 elapsed seconds and a peak RSS of 475.16 MiB across
the separate maxima. Fixed wave order confounds method and startup cost.
No claim follows about end-to-end production latency, simultaneous RSS,
total machine CPU, estimator speedup or cost per independent request.

A [regression test](https://app.buildbuddy.io/invocation/c5f0df9b-cea1-48c0-bf4e-030244502a59)
exposed cancellation in high-dynamic-range assignment contrasts.
The [corrected recurrence](https://app.buildbuddy.io/invocation/3cee7c94-3778-438f-a609-b21a42b8eb60)
uses an exact fallback for poorly resolved responses. The qualified
range here is the archived synthetic input. The test-only module and
its unit tests are excluded from the Amarth wheel. Neither acceptance
of a new model nor a change in routing, rights or deployment follows.
