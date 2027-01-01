# Expert review allocation on industrial fault rankings

**The graph helped. Allocation helped on average, while missing every
useful probe review in the test split.** The comparison is retrospective.
It neither establishes a superior causal mechanism nor warrants activation.

## Attribution at the locked seven-review cap

The two components of the test contrast are separable.

1. At seven uniform calls, moving from autonomous TimeRank to direct
   graph advice adds **0.220238 MAP@3** (0.178571 to 0.398810).
   This includes the information supplied by the graph and its use.
2. Holding that graph, operator and number of calls fixed, selective
   allocation adds **0.054762 MAP@3** (0.398810 to 0.453571).
   Validation adds 0.027778. The separately routed official CausTR control
   adds 0.055952 on test and reaches 0.457738. There is no superiority
   over that provider. No advantage is attributable to the ESKG carrier.

For G, training on single versus multiple active alarms gave respective
mean AP gains 71/168 and 1001/1620 from eight and nine contributing
scenarios. P gave 145/336 and 1001/1620. Both providers predict probabilities
421/672 and 47/54 of strictly improving AP. Both strata have positive gain,
so filtering contributes zero. The rule is equivalent here to simply
prioritizing multiple alarms. This comparison cannot credit learning over
that heuristic.

On test, selective G gives each of ten multiple-alarm cases probability
7/10 and each of four single-alarm cases zero, versus 1/2 for all under
uniform review. That shifts two expected consultations. The actual
average gain was 11/20 versus 1/6, giving exactly 2 × (11/20 − 1/6) / 14
= 23/420. It improves 4.2 top-one leads in expectation versus 3 uniformly,
with zero observed top-one regressions in both. The new leads do not
recover all simultaneous faults. Complete-set recovery within three
places remains only 0.371429. The probability of strictly improving AP
on selected reviews falls to 0.8 from 6/7. The four skipped single-alarm
cases would all have improved. The Brier loss of the improvement forecast
is higher in this selected population. No recalibration occurred.

### Post hoc composition check

Only the probe scenario has both strata in each split. The test MAP
contrast is +0.116667 in coolant, +0.133333 in hydraulics and −0.066667
in probe. For a descriptive decomposition, give each subsystem the same
expected number of calls as selective G and randomize uniformly inside it.
This is feasible by first drawing the original allocation and then permuting
its seats within each subsystem. No extra data, refit or new evaluation.
The subsystem-aware comparator uses metadata unavailable to the policy.

| Split | Uniform | Same subsystem mix | Selective | Between systems | Within systems |
|---|---:|---:|---:|---:|---:|
| Validation | 0.559524 | 0.591931 | 0.587302 | +0.032407 | −0.004630 |
| Test | 0.398810 | 0.460238 | 0.453571 | +0.061429 | −0.006667 |

The test gain comes entirely from moving capacity between systems.
Within systems, the remaining difference is adverse. The corresponding
within-system term for top-one membership and joint recovery is zero.
Alarm count is a proxy for this mix even when subsystem IDs are removed.
Transfer to different machines or scenario frequencies is unproven.

## Frozen methods and limits

[Protocol](TRIAGE.md) signed at `8e4aa71ad475a5effe57b1eb0414dfefef5adb71`.
The retrospective comparison uses the [official providers](README.md) on
100 HIL fault runs of [causRCA](https://doi.org/10.5281/zenodo.15876410).
The release supplies the diagnosis cutoff, expert graph and manipulated
channels. The 170 ordinary recordings are outside this task. No simulated
inspection of truth or change to the original ranking protocol. No seed
is needed. All random tie allocations are integrated exactly.

A is the unmodified autonomous TimeRank response. G promotes direct
parents of active alarms already present in A. P is the original
expert-informed CausTR response. Amarth contributes the budget allocation,
not the underlying autonomous ranking. The ESKG peer receives only the
relevant current candidate edges prepared from the expert graph. The
ranking matches delivery by a flat record. This checks faithful delivery
under a local test contract. Neither this equivalence nor any AP change
proves an advantage of the carrier, an identified root cause, a repair
effect, an independent witness or distributed authorization.

### Information flow

1. The existing official workers consume only the anonymous prefixes for
   their respective roles. Expert workers additionally see the expert graph.
   Each binding covers the case position, prefix digest, response and
   provider mode under a trusted build. It is not a provider signature.
2. The training custodian reconstructs the 72 training prefixes and
   estimates the mean paired AP difference and probability of strictly
   improving AP separately. Each contributing (system, scenario) gets
   the same weight within a stratum after averaging its runs. These are point
   estimates without transport certificates. A separate preparer uses
   the 28 later autonomous prefixes and their rankings. It sees the batch
   layout. Only three counts per split and an order-independent commitment
   to the full input pass to the allocator.
3. The networkless allocator receives the training aggregates and pooled
   rosters. Its action rejects a mounted replay directory. A missing
   estimate or nonpositive gain excludes a purchase. No order, identifier,
   ground truth or expert response breaks a tie. For a finite common cap,
   [review_shares](../../../platform/amarth/src/amarth/knowledge/triage.py)
   returns exact inclusion probabilities. Independent coin flips with
   those probabilities could overspend and are not an execution protocol.
4. The grader checks scenario separation, reproduces the training release,
   reconstructs the prefixes, verifies graph parity and compares the entire
   plan to one regenerated from the cases being graded. Only then does
   it request evaluation manipulated sets. It applies the same inclusion
   probabilities to individual strata and systems without rerunning the
   budget per subgroup. The archive custodian is trusted and can see the
   full release, including metadata needed for the cutoff. The order of
   calls in the grader is not a physical secrecy boundary against it.

A review is one incident-specific graph-informed ranking. The expert
graph can be shared across incidents. The offline grader materializes all
potential rankings, including unselected ones, so counts of selective
reviews do not measure actual CPU savings. Results describe one exposed
machine with one scenario per subsystem in each evaluation partition.
No deployable calibration or estimate of field benefit follows.

## Reproduction on a BuildBuddy runner

From revision `dc229f98c9c63b8fa5945b7d11fbc67c4df5f89e` use the repository's
Linux BuildBuddy remote execution profile. Invoke only the manual target
below for the graded experiment. The upstream acquisition actions require
the pinned public inputs. Only the aggregate JSON files should leave the
private action. Do not copy the archive, rankings, prefixes, reference
labels or individual decisions to the reporting directory.

```sh
bazel test --config=ci --config=ci-test --lockfile_mode=error \
  --spawn_strategy=remote --strategy=Genrule=remote \
  --strategy=TestRunner=remote --noremote_local_fallback \
  --nocache_test_results --runs_per_test=1 --flaky_test_attempts=1 \
  //benchmarks/science/causrca_eval:triage_replay
```

[Scoped controls](https://app.buildbuddy.io/invocation/adc41f64-4005-478b-bb8a-83712bec1425)
and [repository replay](https://app.buildbuddy.io/invocation/74d3381e-3eb3-4b35-b4d2-94d5641891cb)
on the original code tree `db09852b53c5e159dc472bc9faf2bc573d05672f`.
The [first grading action](https://app.buildbuddy.io/invocation/80e29787-0b6b-42fa-b70f-d8a50b7629cb)
ended with RESOURCE_EXHAUSTED, with no result. Only the manual test's
memory request changed to 6 GB for the
[second action](https://app.buildbuddy.io/invocation/f4b9e4fc-bce3-4984-add5-5cedfe329635).
Tree `fab55468b95f41a65951241e2ffb0c8ebdb64302`. The memory request is not
a measurement of peak memory.

The aggregate `triage.json` SHA-256 is
`dc4d54dcbe7e6f57dcb9b64896aee76b039147ec99ba686f7a453e98a197d689`.
An independent exhaustive subset oracle and aggregate arithmetic check
matched the allocation and expected scores over 60 split, provider and
capacity combinations (2,028 exact checks). They rely on the supplied
stratum summaries, without independently observing the hidden labels.

Measured grading time was 8.038 s elapsed and 7.899 s process CPU, including
the private replay checks and excluding upstream actions and child CPU.
All 28 evaluation cases caused actual transfers on both carriers. Median,
p95 and maximum for flat delivery were 0.042, 0.073 and 0.077 ms.
The Rust peer, including process startup, took 2.927, 8.568 and 21.558 ms.
The measurements cover local test processes and the same advice on
both routes. They cannot establish production latency.

## Half-capacity decision

MAP, top-one membership and joint recovery at three are means over all
14 incidents. Corrections and regressions are expected counts of changes
in top-one membership relative to A. Coverage was 100% in every arm.
Brier is for the event of strictly improving AP, restricted to supported
reviewed mass. It is not a forecast of the cause or of top-one correctness.
The full arm measures calibration over all eligible cases here. An empty
denominator gives a dash. All forecasts were positive so drawing among
positives exactly matched uniform allocation. Full access uses twice the
budget. The hindsight bound sees outcomes and can leave slots unused.

### Test

| Arm | Calls | MAP@3 | Top 1 | All 3 | Corrections | Regressions | Forecast | Observed | Brier |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 0 | 0.178571 | 0.214286 | 0.071429 | 0.000000 | 0.000000 | — | — | — |
| G uniform | 7 | 0.398810 | 0.428571 | 0.285714 | 3.000000 | 0.000000 | 0.800690 | 0.857143 | 0.157683 |
| G positive | 7 | 0.398810 | 0.428571 | 0.285714 | 3.000000 | 0.000000 | 0.800690 | 0.857143 | 0.157683 |
| G select | 7 | 0.453571 | 0.514286 | 0.371429 | 4.200000 | 0.000000 | 0.870370 | 0.800000 | 0.164952 |
| G full | 14 | 0.619048 | 0.642857 | 0.500000 | 6.000000 | 0.000000 | 0.800690 | 0.857143 | 0.157683 |
| G oracle | 7 | 0.559524 | 0.642857 | 0.500000 | 6.000000 | 0.000000 | 0.870370 | 1.000000 | 0.016804 |
| P uniform | 7 | 0.401786 | 0.392857 | 0.321429 | 2.500000 | 0.000000 | 0.800690 | 0.928571 | 0.104773 |
| P positive | 7 | 0.401786 | 0.392857 | 0.321429 | 2.500000 | 0.000000 | 0.800690 | 0.928571 | 0.104773 |
| P select | 7 | 0.457738 | 0.464286 | 0.421429 | 3.500000 | 0.000000 | 0.870370 | 0.900000 | 0.090878 |
| P full | 14 | 0.625000 | 0.571429 | 0.571429 | 5.000000 | 0.000000 | 0.800690 | 0.928571 | 0.104773 |
| P oracle | 7 | 0.547619 | 0.571429 | 0.571429 | 5.000000 | 0.000000 | 0.870370 | 1.000000 | 0.016804 |

| Slice | n | Selective calls | Initial MAP | Uniform MAP | Selective MAP | Full MAP | Selective corrections |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| G coolant | 6 | 4.200000 | 0.333333 | 0.625000 | 0.741667 | 0.916667 | 2.100000 |
| G hydraulics | 3 | 2.100000 | 0.166667 | 0.500000 | 0.633333 | 0.833333 | 2.100000 |
| G probe | 5 | 0.700000 | 0.000000 | 0.066667 | 0.000000 | 0.133333 | 0.000000 |
| G single | 4 | 0.000000 | 0.000000 | 0.083333 | 0.000000 | 0.166667 | 0.000000 |
| G multiple | 10 | 7.000000 | 0.250000 | 0.525000 | 0.635000 | 0.800000 | 4.200000 |
| P coolant | 6 | 4.200000 | 0.333333 | 0.652778 | 0.780556 | 0.972222 | 2.100000 |
| P hydraulics | 3 | 2.100000 | 0.166667 | 0.458333 | 0.575000 | 0.750000 | 1.400000 |
| P probe | 5 | 0.700000 | 0.000000 | 0.066667 | 0.000000 | 0.133333 | 0.000000 |
| P single | 4 | 0.000000 | 0.000000 | 0.083333 | 0.000000 | 0.166667 | 0.000000 |
| P multiple | 10 | 7.000000 | 0.250000 | 0.529167 | 0.640833 | 0.808333 | 3.500000 |

### Validation

| Arm | Calls | MAP@3 | Top 1 | All 3 | Corrections | Regressions | Forecast | Observed | Brier |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 0 | 0.309524 | 0.571429 | 0.000000 | 0.000000 | 0.000000 | — | — | — |
| G uniform | 7 | 0.559524 | 0.678571 | 0.392857 | 1.500000 | 0.000000 | 0.835530 | 0.928571 | 0.087244 |
| G positive | 7 | 0.559524 | 0.678571 | 0.392857 | 1.500000 | 0.000000 | 0.835530 | 0.928571 | 0.087244 |
| G select | 7 | 0.587302 | 0.696429 | 0.458333 | 1.750000 | 0.000000 | 0.870370 | 0.916667 | 0.078532 |
| G full | 14 | 0.809524 | 0.785714 | 0.785714 | 3.000000 | 0.000000 | 0.835530 | 0.928571 | 0.087244 |
| G oracle | 7 | 0.666667 | 0.785714 | 0.500000 | 3.000000 | 0.000000 | 0.870370 | 1.000000 | 0.016804 |
| P uniform | 7 | 0.559524 | 0.678571 | 0.392857 | 1.500000 | 0.000000 | 0.835530 | 0.928571 | 0.087244 |
| P positive | 7 | 0.559524 | 0.678571 | 0.392857 | 1.500000 | 0.000000 | 0.835530 | 0.928571 | 0.087244 |
| P select | 7 | 0.587302 | 0.696429 | 0.458333 | 1.750000 | 0.000000 | 0.870370 | 0.916667 | 0.078532 |
| P full | 14 | 0.809524 | 0.785714 | 0.785714 | 3.000000 | 0.000000 | 0.835530 | 0.928571 | 0.087244 |
| P oracle | 7 | 0.666667 | 0.785714 | 0.500000 | 3.000000 | 0.000000 | 0.870370 | 1.000000 | 0.016804 |

| Slice | n | Selective calls | Initial MAP | Uniform MAP | Selective MAP | Full MAP | Selective corrections |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| G coolant | 6 | 3.500000 | 0.305556 | 0.652778 | 0.710648 | 1.000000 | 1.750000 |
| G hydraulics | 5 | 2.916667 | 0.500000 | 0.750000 | 0.791667 | 1.000000 | 0.000000 |
| G probe | 3 | 0.583333 | 0.000000 | 0.055556 | 0.000000 | 0.111111 | 0.000000 |
| G single | 2 | 0.000000 | 0.000000 | 0.083333 | 0.000000 | 0.166667 | 0.000000 |
| G multiple | 12 | 7.000000 | 0.361111 | 0.638889 | 0.685185 | 0.916667 | 1.750000 |
| P coolant | 6 | 3.500000 | 0.305556 | 0.652778 | 0.710648 | 1.000000 | 1.750000 |
| P hydraulics | 5 | 2.916667 | 0.500000 | 0.750000 | 0.791667 | 1.000000 | 0.000000 |
| P probe | 3 | 0.583333 | 0.000000 | 0.055556 | 0.000000 | 0.111111 | 0.000000 |
| P single | 2 | 0.000000 | 0.000000 | 0.083333 | 0.000000 | 0.166667 | 0.000000 |
| P multiple | 12 | 7.000000 | 0.361111 | 0.638889 | 0.685185 | 0.916667 | 1.750000 |

## All capacities

MAP@3 by cap. Both uniform controls coincide. The budget counts reviews, not training, CPU or journal latency.

| Cap | Test G uniform | G selective | G hindsight | Test P uniform | P selective | P hindsight | Validation G and P uniform | Selective | Hindsight |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 0.178571 | 0.178571 | 0.178571 | 0.178571 | 0.178571 | 0.178571 | 0.309524 | 0.309524 | 0.309524 |
| 1 | 0.210034 | 0.217857 | 0.250000 | 0.210459 | 0.218452 | 0.250000 | 0.345238 | 0.349206 | 0.380952 |
| 2 | 0.241497 | 0.257143 | 0.321429 | 0.242347 | 0.258333 | 0.321429 | 0.380952 | 0.388889 | 0.452381 |
| 3 | 0.272959 | 0.296429 | 0.380952 | 0.274235 | 0.298214 | 0.380952 | 0.416667 | 0.428571 | 0.511905 |
| 4 | 0.304422 | 0.335714 | 0.434524 | 0.306122 | 0.338095 | 0.434524 | 0.452381 | 0.468254 | 0.559524 |
| 5 | 0.335884 | 0.375000 | 0.488095 | 0.338010 | 0.377976 | 0.488095 | 0.488095 | 0.507937 | 0.595238 |
| 6 | 0.367347 | 0.414286 | 0.523810 | 0.369898 | 0.417857 | 0.523810 | 0.523810 | 0.547619 | 0.630952 |
| 7 | 0.398810 | 0.453571 | 0.559524 | 0.401786 | 0.457738 | 0.547619 | 0.559524 | 0.587302 | 0.666667 |
| 8 | 0.430272 | 0.492857 | 0.571429 | 0.433673 | 0.497619 | 0.565476 | 0.595238 | 0.626984 | 0.702381 |
| 9 | 0.461735 | 0.532143 | 0.583333 | 0.465561 | 0.537500 | 0.577381 | 0.630952 | 0.666667 | 0.738095 |
| 10 | 0.493197 | 0.571429 | 0.595238 | 0.497449 | 0.577381 | 0.589286 | 0.666667 | 0.706349 | 0.761905 |
| 11 | 0.524660 | 0.583333 | 0.607143 | 0.529337 | 0.589286 | 0.601190 | 0.702381 | 0.746032 | 0.785714 |
| 12 | 0.556122 | 0.595238 | 0.619048 | 0.561224 | 0.601190 | 0.613095 | 0.738095 | 0.785714 | 0.797619 |
| 13 | 0.587585 | 0.607143 | 0.619048 | 0.593112 | 0.613095 | 0.625000 | 0.773810 | 0.797619 | 0.809524 |
| 14 | 0.619048 | 0.619048 | 0.619048 | 0.625000 | 0.625000 | 0.625000 | 0.809524 | 0.809524 | 0.809524 |
