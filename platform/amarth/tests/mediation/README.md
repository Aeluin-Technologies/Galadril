# Randomized binary mediation development protocol v1

The scheduled BuildBuddy target is `//platform/amarth/tests/mediation:calibration`.
This is an exposed synthetic development panel. The mechanism and estimator
were designed together. Keep the samples out of confirmatory datasets.
The regression target is `//platform/amarth/src/amarth/mediation:mediation_test`.

## Fixed question and grading

Draw 8,000 independent units per repetition, treating the entire repetition
as one environment. In order, draw three independent uniform vectors on [0,1)
from NumPy PCG64 seeded by SeedSequence([402642, family, repetition]), with
zero-based family and repetition. Set X = 1 when the first draw is below
0.5. Set M = 1 when the second draw is below 0.25 + 0.5 X. Set Y = 1 when
the third draw is below the tabulated risk for (X,M) in 00,01,10,11 order.
The estimator receives only X,M,Y and the same declared saturated graph
and design in every environment. The grading constants are independent
of the observed frequencies.

| Family | Repetitions | Risks | Total | Direct | Indirect |
| --- | ---: | --- | ---: | ---: | ---: |
| 0, null | 2,000 | .5 .5 .5 .5 | 0 | 0 | 0 |
| 1, exact cancellation | 100 | .5 .7 .1 .7 | 0 | −.30 | .30 |
| 2, near cancellation | 100 | .5 .7 .17 .77 | .07 | −.23 | .30 |
| 3, non-equivalence | 100 | .5 .7 .25 .85 | .15 | −.15 | .30 |

All effects are risk differences for 1 minus 0. Draw the mediator from the
control law for the direct contrast, then switch its law while retaining
treatment 1 for the indirect contrast. Outcomes and mediator responses
may interact with treatment. The predeclared equivalence margin of 0.10
is specific to these synthetic units. Count a detected offset only if
the total interval lies strictly inside (−.10,.10) and the component
intervals lie beyond ±.10 on opposite sides. An inconclusive result
does not establish the absence of a mechanism.

Grade the full procedure at its method boundary using the same ordered
dataframe schema as a private Amarth scope. Record input SHA-256 over
row-major unsigned bytes, status, point estimates, simultaneous intervals
and decision or refusal on every repetition. Report joint coverage counts,
bias and RMSE by component on estimates, and decision frequency over all
repetitions with separate refusals and errors. A positive decision is false
on families 0 and 3. Report coverage misses and inconclusive results even
on a passing computational check. Retain all repetitions, never stop on a
favorable outcome. An unhandled numerical failure or incomplete output fails
the computational check. No claim of calibrated service performance or
independent replication follows.
