
## identification

Run `bazel test --config=remote //platform/amarth/examples:identification_test --test_output=all`.
The seeded population has a measured common cause Z, treatment X and outcome
Y = 2X + 3Z + noise. The adjusted unit contrast and the mean under do(X=1)
should both be near 2. The last unit retains its own residual and Z in the
counterfactual. This relies on the stated DAG, overlap and additive independent
errors. The observations alone cannot verify those assumptions.
