# Randomized follow-up on a physical wind tunnel

## Admission history

**WIND-1 is blocked.** [Signed protocol](WIND.md) at
`f890153b5918c14bcfc3df18682bb018d41ed67e`.
[Run](https://app.buildbuddy.io/invocation/983319a6-b306-4569-b24d-fc8750e656f3)
on `45ec63707274f10270e5445327e4a38e26ae2cc9` stopped during source
validation before candidate retrieval or scoring. This is neither a
null result nor 28 abstentions. The pinned archive contains 23,449
rows against 23,450 specified. The only count discrepancy is 49/50 for
`validate_load_out`. The archive also records 2,343 actuator levels in
12 protocols as the exact single-precision encodings of 1.1 and 0.01.
The latter discrepancy is representational. The count discrepancy alone
precludes the intended 50-row guarantee.

[Diagnostic](https://app.buildbuddy.io/invocation/7185441f-e559-49f1-a76a-329b283b63a6)
verified these totals and the original refusal after an
[executor resource failure](https://app.buildbuddy.io/invocation/86fd99bd-ef93-4a67-b270-61f366090451)
without a verdict on the archive. No missing row was reconstructed.

**WIND-49 is descriptive only.** [Separate declaration](WIND49.md)
`520eec65440bd30a94349c63e3d5bfa5b0e05a59` retained every experiment and
reduced the protected block for all of them. [Sealed code](wind_replay.py)
`a5d72eb6f1887ffcb2fd1205d58cf5de6966ce7b`,
tree `a5a2a31f16117a274bfed74f476d939ad8d8de06`.
The data, source credit, design links, mixture, priority formula, null
hypotheses and terminal decisions are specified in [WIND-1](WIND.md).

## What changed at the same allowance

**Reusing saved rows gained five crossings. Choosing their destination
added two more under neutral weights. With engineering guidance the
balanced allocator already resolved all 28.** The forecast made no
additional declaration in that setting. A crossing rejects a bundle-level
null under assumptions. We cannot infer the number of true causal edges
or correct decisions from these counts.

Each lane had the same 1,372-row allowance. The fixed design read 49
per stream. Both recyclers preserved all its 20 crossings and stopped
when no unresolved stream remained. The only incomplete protocol
contributed one of these 20 in every lane. It cost 49 rows in fixed,
30 in both neutral recyclers and 29 in the other four recyclers. It
never accounted directly for a gained crossing. Missingness can still
change the ordering and the shared budget.

| Mask | Allocation | Crossed | Unresolved | Paid rows | Max per stream | CPU ms | Wall ms |
|---|---|---:|---:|---:|---:|---:|---:|
| Neutral | Fixed | 20 | 8 | 1,372 | 49 | 27.134 | 27.182 |
| Neutral | Balanced | 25 | 3 | 1,372 | 130 | 32.184 | 32.181 |
| Neutral | Forecast | 27 | 1 | 1,372 | 167 | 70.495 | 70.538 |
| Guided | Fixed | 20 | 8 | 1,372 | 49 | 19.757 | 19.756 |
| Guided | Balanced | 28 | 0 | 1,337 | 158 | 28.800 | 28.880 |
| Guided | Forecast | 28 | 0 | 1,337 | 158 | 62.706 | 62.703 |
| Rotated | Fixed | 20 | 8 | 1,372 | 49 | 20.646 | 20.645 |
| Rotated | Balanced | 25 | 3 | 1,372 | 125 | 28.875 | 28.894 |
| Rotated | Forecast | 26 | 2 | 1,372 | 169 | 63.226 | 63.224 |

### Paired changes and interactions

Each pair counts **gained / lost** current crossings on matched
protocols. The last column subtracts the balanced-to-forecast contrast
under neutral weights from that under the other mask.

| Weight change | Fixed | Balanced | Forecast | Forecast interaction |
|---|---:|---:|---:|---:|
| Neutral → guided | 0 / 0 | 3 / 0 | 1 / 0 | −2 |
| Neutral → rotated | 0 / 0 | 0 / 0 | 0 / 1 | −1 |

Against fixed allocation the guided interactions are +3 with balanced
and +1 with forecast. Rotation gives 0 and −1. Within each mask, moving
from balanced to forecast gained 2, 0 and 1 respectively and lost none.
Twenty protocols crossed in all lanes, five in all recycling lanes only,
one with both guided recyclers and neutral forecast, one with both guided
recyclers and both non-guided forecasts, and one with guided recycling
only. This accounts for all 28 paired outcomes.

The −2 interaction reflects saturation. The neutral forecast reached its
ceiling, and the guided forecast needed over twice the CPU time of guided
balanced for identical decisions. The rotated forecast lost one neutral
crossing. A lower bound on relative capital cannot prevent this regression.

### Where the additional crossings came from

The independent reader recovered all 168 first passages or non-crossings.
All current paths eventually crossed within the **per-stream** oracle
horizon. Buying all those prefixes jointly would have cost 1,454 rows
under neutral weights, 1,337 under guidance and 1,480 under rotation.
Oracle work was never accessible to the allocator.

| Mask | Saved on 20 early paths | Needed above 49 on 8 late paths | Residual after all hits | Ceiling free / protected |
|---|---:|---:|---:|---:|
| Neutral | 308 | 390 | −82 | 27 / 27 |
| Guided | 348 | 313 | +35 | 28 / 28 |
| Rotated | 304 | 412 | −108 | 27 / 27 |

Under neutral weights the balanced and forecast schedules each ended
82 observations short of completing every stream. Balanced spread the
shortfall over three unresolved streams. Forecast concentrated it on one
and completed two additional streams. At this allowance even perfect
foresight could not add another neutral decision. Under rotation, forecast
fell one short of the achievable ceiling.

**Post-grading decomposition.** Guidance brought 23 first passages
forward, left two unchanged and delayed three. The net saving of 117
observations comprises 40 fewer rows on the early paths and
77 fewer rows needed on the late paths. That explains why identical
fixed decisions can coexist with a large benefit from recycling. Rotation
brought eight forward, left one unchanged and delayed 19. The net
cost increased by 26. Comparing a row tariff does not equate experiment
duration or CPU.

The engineering hints are authored hypotheses based on variable names. The flat reader and the Rust ESKG test journal delivered
the same candidate rows. This contrast isolates the value of weighting
the advice. It shows no incremental advantage of journal transport,
GOL, identity resolution or the complete Galadril deployment. Agreement
of the two readers cannot be counted twice.

## Negative control and costs

Predicting the same current assignment from the preceding available
response produced no crossings in any lane or extended oracle prefix.
Each lane left 28 unresolved. All paired contrasts and both ceilings
are zero. These repeated checks share paths and assignments.

| Mask | Allocation | Crossed | Unresolved | Paid rows | Max per stream | CPU ms | Wall ms |
|---|---|---:|---:|---:|---:|---:|---:|
| Neutral | Fixed | 0 | 28 | 1,372 | 49 | 26.331 | 26.327 |
| Neutral | Balanced | 0 | 28 | 1,372 | 49 | 25.905 | 25.901 |
| Neutral | Forecast | 0 | 28 | 1,372 | 49 | 28.688 | 28.685 |
| Guided | Fixed | 0 | 28 | 1,372 | 49 | 26.361 | 26.358 |
| Guided | Balanced | 0 | 28 | 1,372 | 49 | 26.179 | 26.175 |
| Guided | Forecast | 0 | 28 | 1,372 | 49 | 29.022 | 29.018 |
| Rotated | Fixed | 0 | 28 | 1,372 | 49 | 26.739 | 27.394 |
| Rotated | Balanced | 0 | 28 | 1,372 | 49 | 26.295 | 26.291 |
| Rotated | Forecast | 0 | 28 | 1,372 | 49 | 28.638 | 28.634 |

Projection cost 820.670 / 822.884 ms and paired candidate delivery cost
17.486 / 129.830 ms (own CPU / wall). Separate oracle and audit costs were
133.823 / 134.553 ms for current responses and 3,874.041 / 3,879.314 ms for
the negative control. Wall time includes child processes and CPU excludes
them. These are single measurements on a remote worker, excluding archive
download and process startup. The archive was materialized in full.
No live latency percentile or physical acquisition cost follows.

## Independent checks and reproducibility

Use a Linux x86-64 BuildBuddy remote runner for the pinned revision.
Run Bazel with `--config=ci --config=ci-test --lockfile_mode=error`,
`--compilation_mode=fastbuild --nostamp --noremote_local_fallback`,
`--spawn_strategy=remote --strategy=Genrule=remote`,
`--strategy=TestRunner=remote --nocache_test_results`. Invoke these
test targets separately under `//benchmarks/science/causal_memory`.

| Target | Expected outcome | Receipt |
|---|---|---|
| `wind_integrity` | Confirm deviations, require rejection by the original reader | [Source audit](https://app.buildbuddy.io/invocation/900c3358-1870-43bf-bfc2-d5180129efdd) |
| `wind_study` | Historical blocked target, fails admission by design | [Original attempt](https://app.buildbuddy.io/invocation/983319a6-b306-4569-b24d-fc8750e656f3) |
| `wind_descriptive` | All 18 lanes, first-passage oracle and cost checks | [WIND-49](https://app.buildbuddy.io/invocation/08b3810a-e78a-4d79-9e82-9e3cabddaccf) |

Only the pinned acquisition action needs external network access.
The replay uses a network-disabled Firecracker worker. No random seed
is consumed by Amarth. Source generation used 56192837. Never use
the generator to supply the absent observation. Reproduce decisions by
comparing masks, per-stream spend, rejection flags, first passages
and ceilings, omitting clocks. The original private `wind49.json`
is 17,194 bytes. Its SHA-256 including timing is
`a808703e360def8b906bafb817cfc73205fb218f9f62ae63ed5d6a87fee0ae64`
in [the test action](https://app.buildbuddy.io/invocation/bae28b38-cdd6-452e-b5ec-e4dd0b4f7e0b).
Only aggregates are included here.

An independent review reconstructed the fixed and balanced allocations
from first passages, both ceilings, the paired comparisons and the
incomplete-stream contribution. Forecast spends and crossings reconcile.
The terminal table cannot independently replay each internal forecast
priority. The [kernel argument](../../../platform/amarth/src/amarth/knowledge/ACTIVE.md#randomized-follow-up-streams)
is conditional on the stated data-generating assumptions.
[Six coverage targets](https://app.buildbuddy.io/invocation/8aaa1562-6bf9-4fa7-beb6-63c540ade001)
cover 111/111 instrumented lines and 32/32 branches in
`sequential.py` (SHA-256
`fbc10074b6b23db9a8b3df5dfed46639d66a381e68ae0764911c0bca125a258f`).
Those counts apply only to that kernel.

[Architecture, manifest, typing and targeted suites](https://app.buildbuddy.io/invocation/1360e2d5-2eb7-4b5c-b375-d8d5612690c3)
passed on the sealed code, including 54 scientific targets. The repository
type report retained 112 errors outside the changed files. The
[repository-wide run on the original implementation](https://app.buildbuddy.io/invocation/9c9d8753-5ec0-42cb-a7e7-0a922d5d930f)
reported the existing `process_runtime` DNS failure, with the same test
log digest as the previous revision. These results do not clear global CI.

**Decision.** Keep the policy test-only. This archive was selected for
validation on one apparatus. There is no identified population gain,
calibration estimate, sensitivity estimate, empirical family-wise error
guarantee, evidence of better graph discovery or demonstrated reduction
of false causal conclusions. The original protocol remains blocked.
