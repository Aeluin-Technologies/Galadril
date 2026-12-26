# Offline temporal discovery

The [regime profile](REGIMES.md) runs separately with optional OR-Tools.
It assumes piecewise stationary data and can abstain on a provider result.

The [adapter](src/amarth/discovery/temporal.py) uses Tigramite 5.2.10.1
on one authorized projection. It neither reads tenants nor publishes to
Vision or ESKG. The caller must enforce one authority scope, bind the sample
revision to the column order and retain the output under the same policy.
The output lacks a GOL release receipt. Keep it private.

An eligible sample contains 256 to 4,096 consecutive integer timestamps and
two continuous measurements per timestamp. Declare the expected time step
independently. Duplicate times, gaps, nonfinite data and rank-deficient
two-lag histories cause rejection. No filling, sorting, merging, alignment
or method fallback occurs. Separate windows do not count as environments.

Both profiles require a stationary, faithful, causal Markov process,
acyclicity within each tick, adequate history for lags zero to two, absence
of selection effects, and valid serial conditional independence tests.
Analytic ParCorr here assumes a linear Gaussian design. The caller must
justify these assumptions. Admission cannot establish them empirically.

| Provider | Fixed protocol | Interpretation |
|---|---|---|
| [PCMCI+](https://www.auai.org/~w-auai/uai2020/proceedings/579_main_paper.pdf) | Causal sufficiency required. Alpha 0.01, one PC combination, conservative collider rule, reset lagged links, conflict resolution, no FDR adjustment. | Final native marks, unadjusted provider matrix, signed statistics, separating sets and ambiguous triples. |
| [LPCMCI](https://proceedings.neurips.cc/paper_files/paper/2020/hash/94e70705efae423efda1088614128d0b-Abstract.html) | Hidden common causes permitted. Alpha 0.01, one preliminary iteration followed by the final search. Experimental. | Dynamic PAG candidate. Each maximum p-value and its corresponding statistic summarize the provider search. The return omits separators and ambiguous triples. |

Each frame keeps all 12 cells in source, target, nonnegative lag order,
including self-history, contemporaneous mirrors and unresolved marks.
The source occurs at minus lag relative to the target. At zero lag, the
diagonal is padding. Its probability slot is 1 in PCMCI+ and 0 in LPCMCI.
Never count either as a test. Neither method supplies a global significance
claim, a posterior, an identified effect or a named hidden variable.

## Reproducible checks

Run `//platform/amarth/tests:test_temporal` on BuildBuddy. The
[regressions](tests/test_temporal.py) retain the earlier seed-42
500-row transcript, including the spurious Y self-history at lag two.
Compare all 12 unadjusted matrix entries to the recorded reference, with
relative tolerance 1e-10 and no absolute tolerance. The check measures
numerical fidelity separately from recovery of the generating model.

For seeds 41–43, use 2,304 independent Gaussian innovations, discard
256 rows, and keep both series. X has coefficient 0.5 on its previous value.
Y receives 0.6, 0.8 and −0.7 times X at delays zero, one and two. PCMCI+
recovered both positive X-to-Y lags in every trial and missed X's own
lag one in all three. Counting positive lags including self-history gives
6 true positives, 0 false positives and 3 false negatives. Precision is
1, recall 2/3 and F1 0.8. The frozen protocol retains these misses.

The separate LPCMCI fixture hides an independent common innovation added
to both autoregressions. One seed returned two mirrored bidirectional
marks for one contemporaneous adjacency. This single case cannot measure
latent detection accuracy. A direct effect, measurement artifacts and
unmeasured common drivers require additional study, for example paired
observations of a proposed common driver and a controlled intervention.

The two studies have different designs. They do not compare the methods
head to head. Independent time series, nonlinear tests, mechanism changes,
multiple environments, sensitivity, calibration and resource measurements
remain open before service integration.
