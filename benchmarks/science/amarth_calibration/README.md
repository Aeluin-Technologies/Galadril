# LinearDML randomized regression protocol v1

The original targets `replay` and `calibration` retain the historical
point-only measurement contract. The [prospective supplement](INTERVALS.md)
adds `interval_replay` and `interval_calibration` on separate draws. Only
these targets request both pointwise intervals and grade all six bounds.
For the original adapter revision and results see the
[evidence register](../../../docs/src/science/amarth/evidence/README.md).

Freeze [the manifest](protocol.json) before any outcome is inspected. Run on
BuildBuddy Linux with a clean signed tree, test-result caching disabled and one
thread per math library. Record the invocation, exact commit, worker CPU and
memory allowances, and dependency lock with every archive. Use the independent
100-pair **replay** per surface for regression and the separate fixed 2,000-pair
**calibration** per surface for uncertainty. Keep their results separate. No
tuning, early stopping, reclassification of failures or automatic promotion.
The run budget is 900 seconds for replay and 3,600 seconds for calibration.

This is an adapter comparison within the existing binary path of
`EmbeddingConfounderEstimator`. The inputs are scalars. No embedding model,
external dataset, operational release or live authorization is involved.
The [full comparative trial](../../../docs/src/science/amarth/estimation.md)
uses three folds and 64 trees. At 2,000 units the actual adapter chooses two
folds and 32 trees with a minimum leaf of 40. Freeze these actual choices on
both sides. This paired regression cannot replace the four-method trial.

## Design and identification

Each unit receives one randomized treatment T in {0, 1} at time zero. Measure
X and W before assignment and Y one period later, in synthetic outcome units.
For each replicate draw vectors in order X and W independently uniform on
[-1,1], T from Bernoulli(0.5) and U standard normal, all mutually independent.
The potential outcomes share U.

    Y(t) = X + W + X W + t τ(X) + U
    τ(X) = 0 for null, 1 + X for linear

Use the allowed DAG X → Y, W → Y, T → Y with a zero treatment coefficient
under the null. The assignment law, consistency, full observation, independent
units, no interference and support identify the contrast 1 minus 0 with empty
adjustment. X alone modifies the effect. W contributes only prognostic noise
conditional on X and is excluded from both nuisance designs. The estimand is
the average over the **observed** X values, exactly zero or 1 + mean(X). Record
the population ATE (0 or 1) separately. Never grade an interval for this
conditional average against the population ATE. The coefficient on X is 0 or 1.

Each stream uses NumPy PCG64 with SeedSequence on (master, family, surface
index, split, zero-based replicate, purpose). Generate a separate vector of
4,096 IID held-out modifiers using the evaluation stream. Never pass truth or
evaluation outcomes to either fit. Both fits use identical ordered observations,
the same pinned scikit-learn stratified fold policy, and the same fixed provider
seed. Fold randomness is frozen by the production implementation. Independent
datasets give independent repetitions. No sample filtering or trimming.

## Implementations and losses

1. Call the public Amarth estimator with the DAG and modifier, binary mode,
   one worker and zero subset refits. Check returned roles. Recover the affine
   prediction at x as fitted sample mean + slope × (x − training mean X).
   This identity is specific to the fitted scalar linear model. The adapter
   exposes no confidence interval. CATE dispersion is never a standard error.
2. Fit [EconML LinearDML directly](https://github.com/py-why/EconML/blob/v0.17.0/econml/dml/dml.py)
   with fresh LightGBM regression and classification models, the manifest
   settings, binary treatment, no Ray and automatic inference. Match the
   [DoWhy input axes](https://github.com/py-why/dowhy/blob/v0.14/dowhy/causal_estimators/econml.py).
   Evaluate effects on observed and held-out X. Keep the provider's 95%
   interval for the observed average and separate pointwise intervals at
   −0.5 and +0.5. Never transfer an official interval to the adapter.

Alternate execution order by replicate parity. Separate generation, fit and
extraction per path, and grading in nanoseconds. Report order and process peak
RSS. Shared startup, prediction extraction and logging prevent assigning the
timing difference solely to orchestration. No full-service latency claim.

Record all attempts with immutable input digests, including design refusals,
missing inference and errors. Keep point losses, interval coverage and tests
on separate denominators. A crash or exception cannot count as a refusal.
Compare observed mean, slope, held-out predictions and two-sided p-values
when both available at absolute tolerance 1e-10. Preserve availability
differences. Unexpected provider errors or mismatches fail the replay after
writing evidence. Statistical misses are reported, even on a passing replay.

For each path and surface report signed bias, MAE, RMSE and absolute bias
divided by the sample standard deviation of replicate errors. Exact zero
errors yield zero. Nonzero bias at zero variance is undefined and fails.
Compute PEHE as the square root of the mean individual squared error across
held-out units and replicates. The shared noise makes individual truth known.
On complete paired panels resample whole replicates with replacement 10,000
times using the bootstrap purpose at replicate zero. Report the 95th percentile
of adapter RMSE minus 1.05 × direct RMSE for the mean and for PEHE.

Grade each available interval inclusively against its stated target and each
available two-sided test at p < 0.05. Rejection measures type I error only on
the null. Report Wilson 95% intervals over independent repetitions. The replay
is descriptive. For calibration require complete eligible panels, median
absolute standardized bias across the two cells ≤0.10 per target, null
rejection Wilson interval within [0.03,0.07], coverage Wilson intervals within
[0.90,0.98] and paired upper bounds ≤0. Incomplete inference cannot pass its
gate. This experiment supplies no selection among different reference methods.

## Reading the evidence

Read `agreement` and `calibration.verdict` independently in `summary.json`.
The former requires complete numerical pairs and matching p-value availability.
A provider error, including a failed inference extraction, fails execution
after archival. Separate `inference_errors` fields preserve failed operations
and exception types alongside all remaining valid outputs. An absent Amarth
point has ambiguous cause and counts as a missing estimate. Only a documented
support refusal enters the refusal count.

Each entry in `calibration.criteria` applies the rules above. Replay results
are descriptive. For calibration, an in-band rate with a Wilson interval
extending outside the band is inconclusive. An out-of-band rate fails.
A missing interval series is unavailable and a partial panel is incomplete.
Only a complete passing set can yield a positive verdict. The v1 measurement
contract lacks interval outputs, so full calibration cannot pass. A green
Bazel result alone establishes no scientific approval.

Timing records separate input copy, public provider call, subsequent extraction
and total duration. The Amarth public call includes internal identification,
fit and its own extraction. Direct EconML exposes fit separately. Call and
extraction subtotals cover completed predictions only, with their own count.
