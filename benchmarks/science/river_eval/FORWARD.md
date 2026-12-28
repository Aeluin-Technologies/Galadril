# Matched CausalRivers forward regression v1

This extension leaves historical preprocessing, methods and archives unchanged. Both triples are exposed. Neither can serve as validation, fresh testing or independent replication. Use the existing [First_release attribution and archive lock](../rivers/README.md) and the raw window digests in [smoke.sha256](smoke.sha256). Exclude upstream interpolation, scaling, graph labels and optimized thresholds.

## Fixed design

Use East random_3:68 in 2023 and flood random_3:0 in 2024. The same three stations (59, 176, 257) appear in that order. Each recording starts September 9 at midnight and contains 3,010 naive quarter-hour ticks. Require the exact grid. The two years are separate contexts. Each origin ends a trailing 128-row history. Start with rows [0,128), advance four ticks and predict the following four ticks recursively. Each context has 720 origins and two unused trailing rows. Observations from a completed forecast can enter later fits. Training never crosses years or includes its own targets.

Compare persistence and AR(3) from the frozen engine with statsmodels VAR(3) with intercept on all three stations. No tuning. Retain the signed lag matrices in [lag 1–3, response, predictor] order including self-history. Coefficients describe predictive associations. Topology does not identify lags. Fail closed on a malformed grid or nonfinite output. Preserve missing histories and rank failures as unavailable. Pair forecasts across all three methods and both contexts at each station, horizon and relative origin. Count missing targets separately. Retain individual availability and paired MAE and RMSE in original units. No pooling across stations or IID intervals over overlapping histories.

## Revision

The grader reconstructs the screen retrospectively from the initial prefixes.
It did not commit a decision before running the provider. Models are refitted
at every origin within each context. This compares local forecasting protocols
and cannot establish transfer of fitted parameters from 2023 to 2024.
Timestamps come from a small known grid. Their digests are enumerable and
provide no confidentiality about the year.

The initial hypothesis is that a lagged predictive relationship might transfer across years. Compare only the first 128 observations in each context before the first flood forecast. For a complete station, flag an empirical level shift when the flood median falls outside the observed reference range. A gap makes the screen inconclusive for that station. A flag puts transfer under review and leaves common forcing, measurement change and changed dynamics as alternatives. Unflagged values provide no invariance claim. Retain both revisions, their input commitments and post-origin performance. No automatic refit policy change, mechanism replacement, causal claim or intervention follows. The screen has no calibrated error rate.

The private coordinator seals projected prefixes before the forecasting action. Each provider sees one anonymous history. The trusted batch runner processes overlapping histories in order. This does not isolate a malicious provider from other prefixes. The grader rechecks input identities and completeness before using targets. Report exposed regression evidence only. Independent Bavaria validation, unseen regional evaluation, tree and causal-provider comparisons, distributional forecasts, stationarity tests and operational qualification remain open.

## Reproduction on BuildBuddy

Run `//benchmarks/science/river_eval:test_forward` first. The manual test `//benchmarks/science/river_eval:forward_replay` requires the pilot's test-only `river_pair` filegroup. Only public acquisition uses networking. The existing pilot verifies the release. Separate networkless actions prepare histories, forecast and grade. The model input has no graph, raw timestamps, future target field or year label. Request digests bind predictions to exact origins and training rows. These digests are integrity checks under trusted execution, without cryptographic source authentication.

Archive `forecasts.jsonl` in chronological order within each context, East first, and `paired.json`. The latter reports channel indices into the station list, method counts before pairing in the methods array order, missing targets and common-support errors, plus median per-origin changes in signed [statsmodels VAR](https://www.statsmodels.org/dev/_modules/statsmodels/tsa/vector_ar/var_model.html) coefficients from East to flood. The two contexts share stations and the fitted histories overlap. Descriptive changes cannot demonstrate an invariant or altered causal mechanism. A successful test means the replay was complete, even if VAR lost to persistence.
