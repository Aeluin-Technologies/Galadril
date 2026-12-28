# Interventional cancellation in a binary randomized study

The [development protocol](README.md) fixes the contrast and decision margins.
Use [decompose](../../src/amarth/mediation/binary.py) privately on an admitted
Amarth study. The host supplies one independent unit per record, verifies
enrollment and permissions, and sets `max_samples` to the enrollment count.
Missing or duplicate records invalidate the roster. Missing cells or violated
profile requirements withhold the decomposition. A refusal leaves other
identification arguments open. This test-only provider has no operational
routing, persistent authority or automatic learning path.

## Scientific contract

Let X be randomized treatment, M the mediator measured after X, and Y the
later outcome. All are binary. Under the assumed X→M, X→Y, M→Y hypothesis,
let G(b) be an independent mediator draw from arm b. Define R(a,b) as the
population risk under assignment a and the policy G(b). Require consistency,
no interference, IID sampling, complete recording, mediator exchangeability
given assignment, no treatment-induced mediator-outcome confounder and
positive support. These are assumptions even when all four cells occur.

Under this profile, R(a,a) equals the observed arm risk. Write q for
P(M=1 | X=0) and r(m) for P(Y=1 | X=1,M=m). The remaining risk is

    R(1,0) = (1−q) r(0) + q r(1).

Switching treatment first gives R(1,0)−R(0,0). Switching the mediator law
second gives R(1,1)−R(1,0). Treatment and mediator can interact, so reversing
the order defines different components. These population policy effects
do not establish natural effects or individual mechanisms. See
[Vansteelandt and Daniel](https://pmc.ncbi.nlm.nih.gov/articles/PMC5289540/)
and [Miles](https://arxiv.org/abs/2203.00245).

The [interval adapter](../../src/amarth/mediation/intervals.py) applies
[SciPy Clopper–Pearson intervals](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats._result_classes.BinomTestResult.proportion_ci.html)
at 99% to each arm risk, q and both r values. Each underlying count has a
binomial law conditional on its own denominator. The union bound limits
the chance of any missed component to 5% without assuming independence
between intervals. An empty cell withholds the procedure. The guarantee
bounds unconditional noncoverage with issuance, and does not promise 95%
conditional coverage after selection. Evaluating all eight vertices of the
three-dimensional mixture box yields its extrema. Subtracting opposite
bounds projects the simultaneous set onto all three contrasts. The result
can be conservative. It omits structural uncertainty and selection across
studies.

## Two explanations with identical observed frequencies

The [regression control](../../src/amarth/mediation/mediation_test.py)
enumerates U uniform on {0,1,2,3} and V uniform on {0,…,9}, independent
of each other and X. Set M to one when U < 1+2X. In law A the outcome
is one if V falls below (5,7,1,7) indexed by (X,M). Law B uses the same
cutoffs with the indicator U < 1+2X in place of M. Every factual row
coincides. Under treatment 1 and a fresh control-arm mediator draw, the
risks differ, 40/160 in A and 88/160 in B. In B, intervening on M has no
effect. A declared latent common cause forces refusal. Hiding that cause
defeats the interpretation even with unlimited repetitions.

With 8,000 units in the exact A frequencies, deliberately applying
the linear additive model outside its assumptions gives a near-zero
total and a direct estimate of −0.20. The
[initial regression](https://app.buildbuddy.io/invocation/c0bf2d4b-610b-4846-b905-32b4e1755af0)
failed at the expected −0.30. The
[interventional study](https://app.buildbuddy.io/invocation/ad76a0b1-5cc5-408b-a9fd-28a0ceeca23f)
returns total 0, direct −0.30 and indirect +0.30. At 80 units the same
estimates leave the offset decision inconclusive. The misspecification
control illustrates the consequence of an unsupported model. It supplies
no comparison of two methods valid under identical assumptions.

## Development panel

The [BuildBuddy child](https://app.buildbuddy.io/invocation/bda39fb5-a6fd-4d36-8389-b1c3d24fe955)
ran the calibration target in 67.2 s. The separate causRCA generation step
in the same invocation failed. The combined remote tree was
`5bc9b07b53886c5bec81f432e3a8fb6096210bd8`. The two mediation packages
correspond to signed commit `ad4c96e88947cc74a2d015b701a648a8fa1ceb99`
over `516a95ade48c9ce3acb9ce824c6552a1f478a0b8`. The protocol SHA-256
is `ff46a2ee18eed7b19f339c22dab61d177ea25fbe0948cf13a5b56e430831017e`.

All 2,300 repetitions produced complete estimates without refusals or errors.
Every simultaneous region covered all three targets. That high coverage
coincided with poor discrimination near the equivalence margin. For a true
total of +0.07, **81 of 100 decisions were inconclusive** despite 8,000
units per study. Keep this failure visible when planning a trial.
The extra 95% Wilson intervals below describe Monte Carlo uncertainty in
the decision rates. They are unadjusted exploratory summaries.

| Law | Positive offsets | Inconclusive | Wilson interval | p50 / p95 / p99, ms |
| --- | ---: | ---: | ---: | ---: |
| Null | 0/2,000 | 2,000 | 0–0.19% | 24.13 / 28.66 / 34.74 |
| Exact cancellation | 100/100 | 0 | 96.30–100% | 23.69 / 25.19 / 27.19 |
| Near cancellation | 19/100 | 81 | 12.51–27.78% | 23.90 / 25.39 / 26.20 |
| Non-equivalence | 0/100 | 100 | 0–3.70% | 23.81 / 25.12 / 25.72 |

Durations cover the method call on a prepared frame. The worker
reported AMD EPYC 9755, affinity 3, visible cgroup quota 30 CPUs and
memory limit 45 GiB. This differs from the requested eight CPUs and
32 GiB. The measurement window around all families took 58.07 s elapsed
and 57.79 s process CPU with peak process RSS 324,844 KiB. These counters
include generation, grading and artifact writes within the window. These numbers exclude observation
admission, authorization, persistence, network transport and independent
verification. Estimates below are signed bias / RMSE in risk differences.

| Law | Total | Direct | Indirect |
| --- | ---: | ---: | ---: |
| Null | +0.00004 / 0.01142 | +0.00012 / 0.01482 | −0.00008 / 0.00934 |
| Exact cancellation | +0.00034 / 0.01124 | −0.00093 / 0.01167 | +0.00127 / 0.00850 |
| Near cancellation | −0.00011 / 0.01095 | −0.00117 / 0.01078 | +0.00106 / 0.00856 |
| Non-equivalence | +0.00002 / 0.01233 | +0.00021 / 0.01531 | −0.00020 / 0.01090 |

Each family file contains the ordered input digest and method records for
every repetition. SHA-256 commitments from the original run follow.

| Output | SHA-256 |
| --- | --- |
| family-0.jsonl | `5e49741a065cbae1c198d17cf0d42fe497d6b629dec65ac5a8b37f1fb16c074b` |
| family-1.jsonl | `55dc4f39aaecaaf1e7d73f0aac02d9409041c200c4665cabf578437e9b5cea61` |
| family-2.jsonl | `751a9575477dd66ecfd913bfb3267b0dde654ec82aae27a67d78e2c9f4bf1cb2` |
| family-3.jsonl | `e5a84d6bf47dcebe5a44dae0e14b7f60cf2fc41e67eadc3b191d8f54ffe29415` |

These exposed simulations exercise the estimation procedure under known
premises. No claim follows about transfer, operational safety, fresh data,
industrial mechanisms or the relative contribution of other engines.

## Replay and trust boundary

A [review counterexample](https://app.buildbuddy.io/invocation/43fd0b25-871b-4651-913f-b541415b35e0)
reproduced duplicate enrollment when injecting the original provider
directly into `investigate`. The independent panel alignment supplies
ordinal positions, which cannot authenticate the original record IDs.
The trial adapter now exists only inside `decompose`, after checking the
window. The numerical function `estimate_frame` receives an already admitted
frame for development benchmarks. It neither knows the observation IDs nor
provides a reusable investigation receipt.

For reuse of a private binary mediation result, call `verify` with an
independently authorized design, original window and canonical report
bytes. It recomputes the complete study, compares the full serialized
report and returns only the new result. Generic `Report` parsing checks
consistency and can accept estimates from other injected methods. This
profile explicitly rejects that as evidence of correct computation. A
matching replay still uses the same implementation. It cannot certify
the input source, establish unit independence or prove the assumptions.

[The repeat on BuildBuddy](https://app.buildbuddy.io/invocation/9ecaecd7-1402-4b66-b865-e94adcbb810a)
used the review correction `4bf3dcdd59f61267ffc7b6d29fad99f84c5b8ed7`
in combined tree `4ab7a9b584e991c2d322533f2b85454a8ec4418a`. The
regression target passed in 8.3 s and the development panel passed in
63.3 s. All four JSONL hashes and all scientific metrics matched the
original run. Replaying the same data supplies no new independent samples.
