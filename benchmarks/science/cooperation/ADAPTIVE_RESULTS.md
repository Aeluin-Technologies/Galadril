# Current audits recover from a stale source preference

**The registered joint claim failed.** Two of five loss comparisons cleared
the practical margin. Both candidates failed calibration screening. The
clearest benefit came from using current verified examples to reconsider
which source to trust when source reliability reversed. After that audit,
the study did not demonstrate the required incremental benefit from
historical odds or the LI expert. No policy qualifies for activation.

This report closes the [prospective paired study](ADAPTIVE.md) at protocol
commit `8c4e80f1b2abf1cf5ebca4178b877cd31d336cbb`. The estimand is the
constant effect of randomized assignment within known pairs. The study
evaluates estimation when assignment orientation is uncertain. It supplies
no evidence about recovery or orientation of edges in a causal graph.

## Registered decision

Each of 4,000 synthetic environments supplied twelve confirmed current
audit examples and twelve separate randomized test pairs. All 16 policies
shared the same evidence budget, including both sources and historical
disagreement counts. For each of five measurement profiles and two field
layouts, the effect was −1 in 100 environments, zero in 200 and +1 in 100.
The environment is the independent unit. The 64,000 fits are paired.

Loss is min(1, (posterior mean − true effect)²) on **every** environment,
including abstentions. Gain is earlier loss minus later loss. Within each
of the 30 profile × layout × effect strata, let vₕ be the sample variance
of paired differences. The standard error is √(Σ nₕ vₕ) / 4,000. Each
one-sided asymptotic lower bound uses the standard normal 99th percentile
(Bonferroni across five comparisons) and must strictly exceed .02.

| Earlier → later | Gain | SE | Lower 99% | Clears .02 |
|---|---:|---:|---:|---|
| history → critical | .05799536 | .00181420 | .05377490 | Yes |
| current → critical | .00001188 | .00003344 | −.00006591 | No |
| history → adaptive | .04426631 | .00249013 | .03847339 | Yes |
| without_li → adaptive | .00019078 | .00012882 | −.00010889 | No |
| without_history → adaptive | .00005252 | .00004229 | −.00004586 | No |

Both candidates also had to cover at least 3,720 of 4,000 true effects
with central 95% mixture intervals and declare a direction on 60 through
140 of 2,000 sharp nulls. A declaration requires posterior probability of
a positive effect strictly above .975 or below .025. The continuous prior
assigns no mass to an exact null.

| Candidate | Covered | Coverage | False declarations | Null rate | Failed screens |
|---|---:|---:|---:|---:|---|
| critical | 3,509 | 87.725% | 81 | 4.05% | Coverage |
| adaptive | 3,633 | 90.825% | 34 | 1.70% | Coverage and null frequency |

The low adaptive null rate fell below the registered calibration range.
It means fewer false alarms than the lower threshold. These descriptive
screens establish neither equivalence nor safety. No other arm can
replace a registered candidate after opening.

## Where the gain came from

Historical measurements paired a reliable source (R) with one subject to
lot-level distortions (D). A copying source (C) reproduces the intake
regardless of identity. The same source names persist across periods.
The historical choice picked D on all 800 stale environments and R on
all 800 stable ones. Each row has equal weight in the pooled result.
Intervals in this section are descriptive paired 95% intervals.

| Profile | History loss | Current loss | Critical gain vs history [95%] | Adaptive gain vs history [95%] |
|---|---:|---:|---:|---:|
| Stable RD | .083994 | .083977 | .000037 [−.000025, .000099] | .003368 [.001422, .005313] |
| Stale DR | .365220 | .075441 | .289846 [.272068, .307623] | .291403 [.273547, .309259] |
| Copy RC | .081132 | .081132 | <.000001 [−.000000013, .000000055] | .002962 [.001133, .004791] |
| Similar RR | .077559 | .077420 | .000105 [−.000119, .000329] | .003118 [.001193, .005043] |
| Blind CC | .416927 | .416945 | −.000011 [−.000041, .000019] | −.079519 [−.095824, −.063215] |

The next table gives **critical / adaptive** counts. Correct and wrong
signs each use 400 alternatives, false declarations use 400 nulls and
coverage and abstentions use all 800 environments per profile.

| Profile | Covered | Correct | Wrong | False | Abstained |
|---|---:|---:|---:|---:|---:|
| Stable | 761 / 772 | 347 / 324 | 0 / 0 | 14 / 9 | 439 / 467 |
| Stale | 773 / 781 | 359 / 329 | 0 / 0 | 13 / 8 | 428 / 463 |
| Copy | 764 / 778 | 357 / 335 | 0 / 0 | 15 / 8 | 428 / 457 |
| Similar | 776 / 785 | 365 / 337 | 0 / 0 | 14 / 9 | 421 / 454 |
| Blind | 435 / 517 | 32 / 0 | 32 / 0 | 25 / 0 | 711 / 800 |

On stale data, history gave 42 correct and 12 wrong signs. The two-source
booster with current audit weighting alone (`current`) recovered 359
correct signs with zero wrong, matching `critical` on these counts.
The adaptive model assigned mean weight .00433 to the stale source even
with 4:1 historical odds, compared with .00112 under equal odds. Across
profiles, history → critical added 319 correct signs and lost three,
removed twelve wrong signs and added ten null declarations while removing
twelve. The stale contribution alone was .289846 / 5 of the .057995 gain.
The study charged all arms for the audit. It did not estimate the value
of buying twelve labels versus spending that budget elsewhere.

## All policies and retained failures

Bias and RMSE use uncapped errors. Width is the average central interval
width. Covered and abstained use 4,000 environments. Correct divided by
2,000 gives directional power, wrong uses the same denominator and false
uses 2,000 nulls. A directional abstention retains the effect estimate.

| Policy | Loss | Bias | RMSE | Width | Covered | Abstained | Correct | Wrong | False |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| first | .241267 | −.0058 | .5644 | 1.152 | 3045 | 2898 | 963 | 54 | 85 |
| limited | .211258 | .0036 | .5232 | 1.203 | 3240 | 2886 | 1016 | 39 | 59 |
| history | .204966 | .0023 | .5142 | 1.155 | 3219 | 2729 | 1144 | 44 | 83 |
| challenge | .214804 | .0025 | .5390 | 1.143 | 3176 | 2710 | 1141 | 60 | 89 |
| critical | .146971 | .0034 | .4294 | 1.151 | 3509 | 2427 | 1460 | 32 | 81 |
| current | .146983 | .0035 | .4294 | 1.151 | 3508 | 2431 | 1456 | 32 | 81 |
| draws | .204862 | .0026 | .5142 | 1.161 | 3219 | 2738 | 1137 | 43 | 82 |
| conditional | .204793 | .0026 | .5141 | 1.161 | 3224 | 2744 | 1132 | 44 | 80 |
| exact | .204800 | .0026 | .5141 | 1.161 | 3226 | 2745 | 1132 | 44 | 79 |
| calibrated | .239738 | .0027 | .4945 | 1.409 | 3381 | 2948 | 1021 | 0 | 31 |
| adaptive | .160700 | .0026 | .4023 | 1.323 | 3633 | 2641 | 1325 | 0 | 34 |
| without_li | .160891 | .0026 | .4027 | 1.328 | 3637 | 2657 | 1309 | 0 | 34 |
| without_history | .160753 | .0026 | .4023 | 1.323 | 3632 | 2639 | 1327 | 0 | 34 |
| hard | .148746 | .0037 | .4315 | 1.120 | 3469 | 2354 | 1509 | 32 | 105 |
| semi | .162521 | .0032 | .4069 | 1.375 | 3794 | 2522 | 1429 | 0 | 49 |
| joint | .165697 | .0031 | .4146 | 1.434 | 3822 | 2448 | 1476 | 2 | 74 |

The old agreement challenge performed worse than static history. Its
cutoff is heuristic under lot dependence. Thresholding adaptive inputs
(`hard`) reduced capped loss but added 32 wrong signs and 71 false
declarations relative to `adaptive`. Joint feedback met the numerical
screen ranges while increasing capped loss relative to adaptive. None
of these observations changes the registered decision.

## Attribution and calibration

The following readings explain the result after opening. Identity scores
cover 48,000 positions per policy, including 24,042 links and 23,958
nonlinks. ECE uses ten fixed equal-width probability bins. Ties at .5
are separate. The `hard`, `semi` and `joint` metrics use the same frozen
adaptive probabilities before thresholding or feedback.

| Policy | Brier | ECE | False links | Missed links | Ties |
|---|---:|---:|---:|---:|---:|
| first | .23348 | .23919 | 7590 | 3744 | 0 |
| limited | .19439 | .19732 | 6792 | 3632 | 0 |
| history | .18196 | .18821 | 5272 | 3595 | 0 |
| challenge | .20390 | .21067 | 9845 | 7 | 0 |
| critical | .10774 | .11663 | 5257 | 8 | 0 |
| current | .10772 | .11665 | 5255 | 6 | 0 |
| draws | .18171 | .18910 | 5084 | 3595 | 15 |
| conditional | .18162 | .18922 | 5061 | 3594 | 0 |
| exact | .18161 | .18931 | 5078 | 3595 | 0 |
| calibrated | .10796 | .02669 | 5078 | 3595 | 0 |
| adaptive, hard, semi, joint | .06141 | .03098 | 5127 | 9 | 0 |
| without_li | .06323 | .03453 | 5338 | 9 | 0 |
| without_history | .06138 | .03107 | 5129 | 7 | 0 |

* **Verified field.** Limited → history adds birth comparisons and
  refits the booster. Gain was .006292 [.004410, .008173]. The change
  removed 1,520 net false links and 37 net misses but added 24 net null
  declarations and five wrong signs alongside 128 net correct signs.
  Role verification was mandatory. This comparison cannot isolate a GOL
  service effect relative to an equivalent verified export.
* **Memory.** The ESKG historical cut supplied past counts. Adding their
  preference to equal source odds changed the net number of correct
  signs by +4 for critical and −2 for adaptive. The experiment leaves
  the value of other forms of memory open.
* **LI approximation.** Against enumeration on the same LI transfer,
  mean squared probability discrepancy fell from .000105762 for 128
  draws to .000014139 for conditional updates. Conditional → exact
  changed five directional decisions with gain −.0000072. Enumeration
  uses the working partition prior (2,1,1,1,1)/6 while the generator
  used (3,1,1,2,1)/8. Numerical precision cannot resolve that mismatch.
* **LI contribution.** Adding exact LI to the adaptive pool removed 211
  net false links with equal misses and added 16 net correct signs.
  Two false declarations appeared and two disappeared. Small average
  loss gains obscured worse loss on nulls and on the blind profile.
  Expert weights include neutral components and do not estimate the
  probability that a source or model is correct.

### Why probability accuracy, interval coverage and loss disagree

Here Δ is **later minus earlier risk**, reversing the gain convention.
Positive values mean deterioration. Nulls and alternatives each contribute
half. The capped loss removes the excess squared error above one.

| Change | Δ capped null | Δ capped alternative | Δ capped pooled | Δ uncapped MSE | Δ covered |
|---|---:|---:|---:|---:|---:|
| exact → calibrated | −.034364 | +.104239 | +.034938 | −.019738 | +155 |
| adaptive → semi | +.007150 | −.003509 | +.001821 | +.003753 | +161 |
| adaptive → joint | +.017433 | −.007439 | +.004997 | +.010059 | +189 |
| semi → joint | +.010283 | −.003930 | +.003177 | +.006306 | +28 |

Audit weighting of probability slopes on the historical source improved
Brier and ECE without changing a link decision. Shrinking estimates toward
zero removed 44 wrong signs and 48 false declarations, but also removed
111 correct signs. Stale and blind alternatives drove the capped loss
penalty. The cap already limits the cost of large errors.

The effect model enumerates supported orientations among 4,096 under
a product of marginal probabilities. It omits residual dependence due to
common sources and lots. Semi and joint allow transient response feedback
with influence .5 and 1 respectively. No response updates a stored link.
When both sources copy, there is no independent sign anchor. Under neutral
probabilities a global sign flip preserves the orientation weights while
reversing the conditional effect mean.

In that blind profile, adaptive assigned mean neutral weight .96664 and
abstained on every direction. On the 400 blind alternatives, mean interval
width rose from 1.883 to 2.482 and 2.869 for adaptive, semi and joint.
Coverage rose from 117 to 315 and 369. All 400 blind nulls stayed covered.
Those 198 and 252 extra covered alternatives offset **37 and 63 fewer**
covered environments elsewhere. Both wrong joint signs occurred in the
blind profile. Its aggregate coverage therefore conceals a trade-off.

## Recorded cost

Times below are per-environment elapsed milliseconds and totals in
seconds across 4,000 environments. Shared scoring and routing precede
the separate effect fits. The combined row measures their sum per
environment. The quantiles cannot be added.

| Stage | Median ms | p95 ms | p99 ms | CPU s | Elapsed s |
|---|---:|---:|---:|---:|---:|
| Shared scoring | 443.973 | 497.444 | 563.119 | 1439.640 | 1638.116 |
| Shared routing | .324 | .357 | .372 | 1.310 | 1.315 |
| Shared combined | 444.306 | 497.768 | 563.479 | 1440.950 | 1639.431 |
| History fit | 1.659 | 2.396 | 2.691 | 6.958 | 6.970 |
| Critical fit | 1.646 | 2.392 | 2.665 | 6.920 | 6.930 |
| Adaptive fit | 1.963 | 2.509 | 2.738 | 7.907 | 7.918 |
| Hard fit | .051 | .086 | .124 | .212 | .215 |
| Semi fit | 1.955 | 2.779 | 3.527 | 7.977 | 7.991 |
| Joint fit | 1.956 | 3.229 | 3.931 | 8.222 | 8.237 |

Four blocks per stage ran on BuildBuddy with one numerical thread.
Maximum action wall time was 470.508 s for blind scoring and 29.691 s
for fitting against 1,800 s each. Peak reported RSS was 248,074,240 and
52,912,128 bytes respectively. Blind RSS takes the larger of worker and
largest child and excludes simultaneous process-tree aggregation.
Maximum fit CPU per policy per block was 2.25132 s against 600 s. Summed
action CPU / elapsed seconds were 1,474.824 / 1,676.981 for blind and
106.775 / 107.090 for fit. These totals overlap the stage measurements.
They cannot predict concurrent service throughput or end-to-end latency.

## Evidence and offline reproduction

The [opening ledger](../../../docs/src/science/amarth/ledger/paired-openings.json)
at `651f4f05ad570ca92e98b96c4d0dc70a95ecfedc` has SHA-256
`98cfc373b804c9defd8d44630c902af533282fd96a4f4517838ffb3b14daa64e`.
Each action used assembly `3fe2382473824a13385bb3214c2f9f3116e6c560`
plus one committed input envelope. The blind action used the GOL role
check, ESKG core with synthetic authority and T1 LI-ESKG peer. Scores
were sealed before responses and fits before truth. The chain review
reconciled eight action manifests, three model digests against the
transport control, ordered inputs and aggregate calculations. Separate
identity and risk readings explain the decompositions above.

Verify SHA-256 of `Galadril-cooperation.zip` against
`e8f69c77c5edd3360f39c55f9ae8eab270be3e0d24d1c75db6abd41ffc24f8f5`.
Extract the entire archive. From its root with CPython 3.13.15,
Pydantic 2.14.1, NumPy 2.5.4 and SciPy 1.18.1, run the retained verifier.

```sh
python -IB audit/paired-verify.py
```

The verifier checks openings, forecasts and fit results and reproduces
the grading tables and verdict without new draws or provider calls.
See `audit/paired/` for the full contrasts, calibration bins, per-profile
weights, discrepancies and clock summaries. Clocks are retained observations.
The archive omits raw logs and complete peer wires. The signed record
relies on trusted local custody and one signing key. It cannot independently
attest seed freshness, undisclosed access, remote isolation or distributed
authorization. Reproduction after disclosure supplies no new holdout.
The fixed stress mixture provides no estimate of real-world prevalence,
onset time of source drift or safety in a new population.
