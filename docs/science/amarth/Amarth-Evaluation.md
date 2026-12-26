# Amarth evaluation

Draft 1 · `amarth.evaluation/1` · qualification protocol. No new scores
or deployment evidence. Report each task, population and assumption
profile separately. Pin exact package sources, licenses, matrix adapters,
runtime, random tapes, compute ceilings and evaluation revision before
comparison. No library is an infallible oracle.

## Blind evaluation and admission

The private coordinator freezes a task manifest with channel universe,
allowed inputs, observation and availability cutoffs, split groups,
primary endpoints, uncertainty procedure, tie policy, baselines, tolerances,
minimum answer rates, sample size, multiplicity rule and exclusion policy.
Separate scenario families, shared subjects, relational components, future
blocks and held-out environments as the design requires. Fit transforms
and tune only within eligible training folds. Keep test-fold transforms
under coordinator control. Purge overlapping outcome windows.

Use distinct storage, credentials, mounts, processes and network policies
for authoring, model execution and scoring. Workers receive only the
allowlisted projection with neutral aliases, design metadata and declared
premises. Keep annotations, generator seeds, unchosen outcomes, answer
graphs, scorer packages, alignment keys, archives, caches and split hints
out of workers, logs and intermediate artifacts. A supplied graph in an
identification task is a premise. It cannot serve as discovery input in
a blind task. Oracle CI unit tests run separately from empirical evaluation.
Seal ordered predictions, failures and proposals before opening labels.
A sequential trial reveals only scheduled observed feedback. Verify denied
opens against archive copies and scorer, and swap the private answer key
while requiring identical worker transcripts.

## Test matrix

| Suite | Matched comparisons and counterexamples |
| --- | --- |
| [causRCA](../../../benchmarks/science/causrca_eval/README.md) | Keep official cutoff, channels and scenario split. Compare autonomous last-state controls separately from expert-assisted ranking. Only allow expert priors for explicitly assisted ranking when disjoint from the scored labels. Never supply the graph used to grade discovery. Preserve upstream Prec@k and MAP, full cohort and overlapping held-out subset. A single held-out scenario cannot estimate across-scenario uncertainty. |
| [CausalRivers](../../../benchmarks/science/river_eval/README.md) | Compare VAR(3), null and discovery graphs on identical station order, split and window, effects in rows and causes in columns, excluding diagonals. Freeze lag-to-summary projection. Separate pooled and per-graph AUROC, fixed threshold and truth-optimized ceilings. Report failures including absent channels. Six-hour interpolation and full-window scaling remain discovery-only. |
| Static and selected SCM | Compare PC-Stable, FCI, RFCI and GES to pcalg and causal-learn on matched profiles. Include isolated variables, weak and cancelling paths, nonlinear dependence, collider selection, hidden common causes and faithfulness failures. Add LiNGAM and NOTEARS under changed noise and scale. |
| Temporal and multisource | Compare Tigramite PCMCI, PCMCI+, LPCMCI, JCI, ICP and appropriate CD-NOD variants on stationary series, contemporaneous colliders, shared delayed drivers, changed inclusion, intervention on target, aliasing and irregular samples. Test gain drift versus mechanism shifts, switching models, PCA, CaDRe and TRACE at their declared recovery equivalences. |
| Relational | Compare RCD and RelFCI oracle runs over independent schemas, high fanout and path intersections. Grade canonical dependencies and per-perspective marks independently. Hold out whole networks for empirical claims. Vary uncertain linkage and forbidden cross-component joins. |
| Identification | Exhaust positive finite SCMs in a bounded domain by intervening independently. Compare evaluated functionals with causaleffect and, only for matching classes, PAGId, cfid and Autobounds. Test front-door and bypass, bow, collider descendant, wrong-query obstruction, unsupported selection and counterfactual coupling. Mutate premises and proof steps. |
| Estimation and decisions | Compare randomized contrasts, unadjusted regression, zero effect, verified DoWhy, DoubleML, EconML and GRF on matching estimands. Vary propensity support, nonlinear modifiers, longitudinal treatment feedback, interference and target shift. Compare frozen policies, equal-cost random probes and noncausal forecasts on fresh units. Keep analytical reference outcomes private. |
| Missing factors | Simulate common cause, hidden mediator, moderator, measurement error, drift, autocorrelation, functional misspecification and pure noise. Evaluate discrepancy detection independently of cause classification. Score proposed measurements by subsequent discrimination and cost. Penalize fabricated entities and unsupported unique explanations. |

## Scoring rules

- For skeletons use unordered pairs over the full fixed vertex universe.
  Report TP, FP, FN, precision TP/(TP+FP), recall TP/(TP+FN) and
  F1=2TP/(2TP+FP+FN). Undefined ratios remain unavailable with counts.
  For simple graphs charge one SHD edit per missing, extra or differently
  marked adjacency, including one for reversal. For ADMG bows grade directed
  and bidirected layers separately. Preserve official scorer conventions
  separately. Match DAG to DAG and class to class, converting private truth
  to its equivalence class before scoring an observational search.
- Report endpoint precision, recall and F1 by mark, accuracy on compelled
  endpoints with coverage, and unsupported commitments on variable marks.
  Include class validity, conflicts and search truncation. For lagged
  edges report exact source-target-lag F1 including self-history. On each
  ordered pair match maximum-cardinality lags by minimum total absolute
  lag difference, report matched error and unmatched counts. Report
  held-out shifts as paired differences where a valid pairing exists.
- Define Accuracy@1 and Accuracy@3 as the fraction of all eligible runs
  with any true root in the first k unique candidates, deterministic alias
  ties and abstentions scored as misses. Upstream causRCA Prec@k instead
  requires all m manipulated variables by rank m+k−1. For true ranks 1
  and 3, Accuracy@1 is one while Prec@1 is zero.
- For each identified estimand report bias, MAE, RMSE, interval coverage
  and width by scale, support and regime. For sets report containment,
  width and sharpness evidence. Compare CATE to known conditional means.
  For forecasts report rolling-origin MAE, pinball loss and predictive
  coverage by horizon. Assess policy utility and regret only under a
  qualifying evaluation design. Keep Monte Carlo, sampling and structural
  uncertainty distinct.
- For calibrated event probabilities report reliability by frozen bins,
  Brier score and bin counts. For effect calibration compare held-out
  design-based grouped contrasts with predictions and report intercept
  and slope. No probability calibration for p, q or rank scores. Report
  missing-factor precision and recall, false alarms per unit time and
  detection delay, answer coverage, risk conditional on answering,
  missed identifiable cases and inappropriate point claims. Preserve
  every failure in denominators or a separate explicit disposition.

Use independent graph, network or scenario replications for paired
uncertainty, or justified temporal blocks. For example, 2,000 independent
replications at 95% coverage give nominal Monte Carlo standard error
√(0.95×0.05/2000) ≈ 0.0049. Report binomial intervals and paired differences.
Select study-specific counts and acceptance margins before truth access.
An all-abstaining engine cannot pass. Require zero unauthorized disclosures,
invalid proofs accepted and numerical point claims against verified
nonidentification in the tested domain. Retain the
[existing study examples](../../../docs/src/studio/causal-investigations.md)
as characterization, including observed undercoverage. Never extrapolate
their interval behavior to different estimators.

## Resource and isolation ledger

Scale graph size, sample count, degree, districts, horizon, fanout,
identity draws and independent concurrent tenants geometrically beyond
fixture sizes under unchanged ceilings. Record cold and warm p50/p95/p99,
CPU, peak resident memory, throughput, queueing, contention, synchronization,
projection time and bytes, index size, candidate and CI counts, insertion
and deletion cost, incremental versus cold recomputation, certificate
bytes and verification time. Include rejected jobs and worker startup,
transfer, serialization and recovery costs. Compare bounded local execution
with Ray over independent replications only when measured work amortizes
distribution. Preserve deterministic reductions.

Pair raw histories through admission with changed hidden documents,
relations, protected identities, foreign tenants and learned artifacts.
Repeat cold, warm, evicted, interrupted and with foreign queues full.
Revoke a discarded contributor during ranking, fitting, checkpoint restore
and publication. Compare visible bytes including errors, order and empty
responses. Compare current computations to cold replay and custody to
same-history replay. Report both gate race orders. Separate upstream
refusal from actual Amarth dispatch as in the
[IFC audit](../../../benchmarks/AMARTH-IFC.md). Empirical checks cannot
certify all timing channels or distributed enforcement.
