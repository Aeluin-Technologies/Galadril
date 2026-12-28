# Static discovery panel v1

Preregistration for the static row of [discovery](../../../../docs/src/science/amarth/discovery.md). Existing seeds 41–43 and their different slopes remain regression tests. No parameter tuning or experimental data enter this panel.

Freeze causal-learn 0.1.4.8 (wheel SHA256 `8c8d408c0b2fecdf150584cbcd8271efeb590e692b8e7f6f67ed215339a094e6`, dependencies in the repository lock). Use the same binary64 rows in the adapter and a separate call to the official API. PC uses stable Fisher Z at 0.01, rule 0, priority 2. FCI uses Fisher Z at 0.01 with unrestricted depth and path length. GES uses local_score_BIC with lambda 0.5. No randomized search, RFCI approximation or conversion to a DAG.

## Population and targets

For each scenario i, draw a row-major array of 2,048 independent standard Gaussian noise vectors in order X,Y,Z,W (append U only for 4). Use NumPy default_rng with SeedSequence entropy (20261226,1,i,split,r) for repetitions r=1..100, split 2. Reserve split 0 for development and 1 for validation. Pair all methods on r. Use independent child streams for controls. Add the listed terms to the corresponding noise in causal order.

| i | Mechanisms | Scoreable class |
|---|---|---|
| 1 | Y += .8 X − .8 Z, W += .8 Y | Strong primary. CPDAG X → Y ← Z, Y → W. PAG X o→ Y ←o Z, Y → W |
| 2 | As 1 with all slopes of magnitude .2 | Same class, weak stress |
| 3 | Y += .8 X, Z += .8 Y, W += .8 Z | Chain with no collider. All three adjacencies reversible in CPDAG, circles at both ends in PAG |
| 4 | Y += .8 X − .8 U, Z += .8 W + .8 U, hide U | FCI only. PAG X o→ Y ↔ Z ←o W. PC and GES must refuse declared insufficiency |
| 5 | Replace X by X² in 1 | All refuse declared nonlinearity |
| 6 | Retain only Y > 0 in 1 | All refuse declared outcome selection |

These hand-derived targets follow from unshielded colliders and the required noncollider at Y on the path to W in 1 and 2. Two colliders compel the middle arrowheads in 4. No hidden variable is named by discovery. Admission checks evaluate supplied declarations only. Excluded profiles receive no provider call or accuracy score.

## Analysis and decisions

Retain every repetition including failures, warnings and raw matrices. Require exact native endpoint agreement for each successful adapter call. Compare adjacency sets and compelled (node, neighbor, mark) sets with micro precision, recall and F1. Ignore predicted circles and reversible CPDAG edges for mark scoring. Count claims on ambiguous truth endpoints separately, excluding them from mark F1. Extra adjacencies with definite marks yield false positives. A wrong definite mark yields both a miss and a false positive. Missing compelled marks are misses, including on refusal or failure. Undefined ratios are null. Report conditional totals on returned graphs separately. SHD counts unordered pairs with changed native endpoint pair once, including absence, separately by family. Also count skeleton edits. Compare skeleton F1 with uniform random subsets of the six possible pairs matching each predicted density.

Report replicate distributions and percentile 95% intervals from 2,000 paired resamples of the 100 repetition IDs per scenario (entropy 20261226,1,i,2,0), including differences against density controls. Only scenario 1 has recovery thresholds, separately per method, unconditional skeleton F1 ≥ 0.85 and compelled-mark F1 ≥ 0.80. Report threshold failures without discarding results. Any provider mismatch, failed execution, unexpected admission or missing refusal invalidates a clean replay. No finite-sample calibration, identification, class certification, performance or operational claim.

Run the manual Bazel test on BuildBuddy only, one worker process, one BLAS thread, 900 s budget. Preserve undeclared outputs with the invocation and commit. Elapsed times include cold imports, peak RSS is cumulative on Linux. A subsequent change to the protocol requires a new version and fresh holdout.

## Replay audit after the first run

Keep the first experiment at `2f2a9ad4` unchanged. The audited writer adds per-call adapter_status and reference_status to trials, with separate counters in each summary. Never infer these fields for historical records. A rerun on the same seeds checks accounting only. It cannot provide fresh independent evidence.

A failed search leaves the other call and its matrix intact. Only the adapter's explicit singular, unstable or nonfinite input covariance checks count as abstentions. Provider, version and decoding errors count as failures. Expected admission refusals require the exact model-level validation reason. Both calls are skipped on design refusal.

A holdout cell requires all 100 ordered repetitions from split 2. Scorable cells require scores and density controls even for missing graphs. A clean replay also requires two successful calls and equal matrices on every eligible repetition, or the prescribed refusal with two skipped calls on each ineligible repetition.
