
## identification

Run `bazel test --config=remote //platform/amarth/examples:identification_test --test_output=all`.
The seeded population has a measured common cause Z, treatment X and outcome
Y = 2X + 3Z + noise. The adjusted unit contrast and the mean under do(X=1)
should both be near 2. The last unit retains its own residual and Z in the
counterfactual. This relies on the stated DAG, overlap and additive independent
errors. The observations alone cannot verify those assumptions.

## paired simulation

Run `bazel test --config=remote //platform/amarth/examples:paired_simulation_test --test_output=all`.
A noisy production stage feeds a stock accumulator for four ticks. The 5th
and 95th percentiles over 64 seeded replications should bracket 8. Increasing
the rate by one raises final stock by exactly four under common random numbers.
Gaussian innovations quantify process noise only. The model omits capacity
and parameter uncertainty. The synthetic node and source identifiers are local.

## pareto

Run `bazel test --config=remote //platform/amarth/examples:pareto_test --test_output=all`.
A deterministic one-step simulation evaluates nine allocations on a finite
grid. Each activation costs one and each channel accepts at most two. The
budget is three. The non-dominated (cost, output) pairs are (0,0), (1,2),
(2,4) and (3,5). Exhaustiveness concerns this grid and these two objectives
only. A preferred trade-off requires a separate decision.
