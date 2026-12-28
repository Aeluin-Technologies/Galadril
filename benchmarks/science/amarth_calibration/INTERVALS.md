# Prospective interval comparison, version 2

The [supplement](intervals.json) inherits the entire [v1 protocol](README.md)
and [manifest](protocol.json) except for the following declared changes.
The [original calibration at a58354c71](https://app.buildbuddy.io/invocation/74d193d4-017c-4949-b5d5-ea210742439f)
and [replay at 4a4f8b6fa](https://app.buildbuddy.io/invocation/f4e83ec4-223e-4c6a-b644-ad1df4d8897f)
retain their unavailable calibration verdict.
Both previous streams remain regression data, never fresh holdouts.

Use split 3 for the descriptive replay and split 4 for the confirmatory run,
with the original master seed, surfaces, sample sizes, folds, thresholds,
bootstrap, provider versions and computational budgets. The assignment is
independently randomized by construction. The caller declares this design
to the public estimator. It requests marginal, pointwise 95% confidence
intervals at the two registered continuous modifier values, in order.
They are neither a simultaneous band nor intervals for individual outcomes.
The third target is the equally weighted average conditional on the observed
training modifiers. None of these three targets includes population sampling.

Compare all six endpoints with independent calls to the fitted direct
EconML provider on the same ordered inputs. Preserve the signed estimates,
probabilities, input commitments and every refusal. The direct fit can
never supply an absent adapter result. A missing interval on either side,
a different modifier order, or an endpoint difference above the inherited
absolute tolerance fails the numerical comparison. Grade the three kinds
of coverage separately on each surface using the original Wilson rules.
Preserve incomplete or failed gates even if other criteria pass.

No settings may change in response to these results. A software correction
requires a new signed revision and a labelled replay. Report timings
separately because the adapter now extracts more statistics. Operational
routing, observational assignment, confounding, simultaneous inference and
transport to other populations remain outside this comparison.
