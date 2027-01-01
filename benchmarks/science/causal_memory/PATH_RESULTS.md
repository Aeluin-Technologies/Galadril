# Active review of river paths

**Retain as an offline experiment.** Adaptation can recover a missing
certificate. With uncertain evidence its small advantage on the priced
probability score does not extend to the priced decision loss. No independent
causal mechanism, field reliability or benefit of combining engines follows.

## Design and verification

[Protocol](PATHS.md) signed at 88b9096de. The [kernel and security contract](../../../platform/amarth/src/amarth/knowledge/ACTIVE.md)
describe the domain code at f0d8136c2. The scientific implementation was frozen at
`c7ee2a709c3ae1864def28ed0a8a7313b88ab1e2`, tree
`f8e333a81ec70eaf166366e77c8ecd21e84f0e8a`. No sampling seeds.
The historical [topology experiment](BAVARIA.md) remains unchanged.

1. The [exhaustive control](https://app.buildbuddy.io/invocation/b82a06d0-f1b4-4834-a9fe-7ccd02525cad)
   independently scores all 29 admissible fixed sets and every feasible
   one-step continuation, across 128 masks. Its expected output SHA-256
   equals the [blind forecast](https://app.buildbuddy.io/invocation/380016d8-b599-442b-b728-6bc3e8cf6267)
   table, `448c67cf82eae058b7f65779a3e2c2e638c166c1ef6e8c271a457f55b8f24f24`.
   Both transports delivered the same exact inspection prefixes.
2. After signing the forecast and control manifests, the separate
   [network action](https://app.buildbuddy.io/invocation/5d56483f-b094-4a6e-af34-b1e953798f4c)
   released only induced directed masks and ordinals. All 62 panels match.
   The discharge projection SHA-256 is
   `6985b83e639ee6d795e5192d3c41d4c3b1658ea77c416e5227b3870436f316ae`.
   Selection covers 248 of 494 stations, with 240 used. Two panels lacked a
   complete window. All 24 missing questions are unanswered. No provider
   failures among 60 valid panels. Numerical forecasts concern 720/744
   questions. No loss is imputed to missing probabilities.
3. For reproduction on a remote runner use the three manual/explicit
   targets `//benchmarks/science/causal_memory:noisy_test`,
   `//benchmarks/science/causal_memory:path_forecast` and only after sealing
   `//benchmarks/science/pilot:path_reference`. Use one uncached test run each.
   Verify tree, target, size, SHA-256 and signatures outside the reader. Place
   only authenticated oracle.sha256, plans.tsv, noisy.tsv, policies.tsv,
   costs.tsv and topology.tsv into a fresh private directory. Use Python
   3.13 via uv with the checkout's benchmarks on PYTHONPATH to run
   `python -S -m science.causal_memory.path_score`. Keep the row-level
   artifacts private. Cross-check paths.tsv with the independently frozen
   completion reader, SHA-256
   `ada1f05f5cdec1ed7ea6e15d65e59a41aa67228480e4d3e83f4404c15fe03b7e`.

## Exact inspections

The raw PCMCI proposal matches 43 of 182 directed links, 141 proposed.
Precision is 0.305, recall 0.236 and F1 0.266. These numbers concern the
local benchmark adjacency, not intervention effects. Among the 720
questions, 182 paths have length one, 76 shortest paths have length two,
14 have length three and 448 are unreachable in the induced network.

| Method | Correct path | Correct absence | Wrong | Unanswered of 744 | Checks |
|---|---:|---:|---:|---:|---:|
| Raw graph reachability | 85 | 332 | 303 | 24 | 0 |
| Fixed third question | 194 | 144 | 0 | 406 | 1,796 |
| Adaptive third question | 222 | 180 | 0 | 342 | 1,796 |

The paired improvement over fixed is 64 of 744 (+8.60 percentage points)
or 64 of 720 valid pairs (+8.89 points). After a first no it is 64 of
538. Among valid panels 36 improve and 24 tie. Weak dominance is structural.
After a negative direct inspection, the fixed and adaptive third questions
differ on 214 pairs. If x to z is present, only checking z to y can finish
the two-link proof. If absent, only checking x to w can finish ruling out
all exits. Thus the fixed plan cannot strictly win. Neither rule finds
an indirect path of length three. The completion reader checked every verdict.

| Number of proposed relays | Pairs | Fixed | Adaptive | Adaptive with uniform relay |
|---|---:|---:|---:|---:|
| Zero | 630 | 308 | 351 | 350.5 |
| One | 84 | 29 | 49 | 48.5 |
| Two | 6 | 1 | 2 | 1.5 |
| Total | 720 | 338 | 402 | 400.5 |

The guided adaptive plan beats the uniform relay by **1.5** correct in
expectation. It wins on 39 pairs, loses on 36 and ties on 645. Panel
balances are 19 positive, 20 negative and 21 tied. Always choosing the
lower alias gives 403, higher gives 398. Fixed with a uniform relay gives
346.5 (347 and 346), better than guided fixed. With the guided relay,
always checking the other exit gives 362 and always following gives 222.
No post-hoc policy selection. Most of the observed gain is the response
to new information. Relative to the raw proposal, adaptive corrects 198
errors, abstains on 105 errors and also loses 213 initially correct answers
to abstention. Only 204 original correct answers are retained.

## Uncertain inspections

Expected values per valid pair. Loss columns include the stated price where
marked. ECE is the ten-bin absolute calibration gap. Error is unconditional
on answering. No method is allowed to see the true noise regime.

| Accuracy assumed in grading | Policy | Checks | Brier | Priced Brier | ECE | Coverage | Error | Priced decision loss |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Either | Initial | 0 | .57195 | .57195 | .16794 | .23750 | .12778 | .31840 |
| .8 | Fixed | 1.28056 | .47582 | .48862 | .11973 | .52389 | .14167 | .27350 |
| .8 | Adaptive | 1.32167 | .47438 | .48760 | .12156 | .53383 | .14617 | .27592 |
| .5 | Fixed | 1.28056 | .62247 | .63528 | .24998 | .44514 | .19479 | .34631 |
| .5 | Adaptive | 1.30417 | .62614 | .63918 | .25287 | .45521 | .20000 | .34924 |

Only 136 of 720 proposals select a second action conditional on the answer.
At .8 the adaptive advantage over fixed is 0.0010224 in priced Brier.
The priced decision loss worsens by 0.002425 and calibration also worsens.
Relative to the initial decision, neither policy flips a wrong answer
directly to correct or the reverse. In expectation the adaptive policy
converts 225.52 abstentions to correct and 62.24 to wrong, while sending
25.4 correct and 49 wrong decisions to abstention. At .5 the priced Brier
is worse than the initial forecast by 0.06723. Asking when the reliability
model is wrong is harmful.

For the synthetic census of 16,384 mask pairs the corresponding priced
Brier scores at .8 are .28794 initial, .25980 fixed and .25887 adaptive.
All three have zero calibration gap by construction. The adaptive priced
decision loss (.14832) again slightly exceeds fixed (.14811). At .5 both
priced Brier scores (.34876 fixed, .34552 adaptive) exceed the initial
score. The synthetic population checks algebra, without validating the
assumptions on the river network.

## Computation

Blind job in-process wall time 12.027 s, process CPU 11.912 s. Total valid
panel proposal time 10.899 s, median 167.53 ms, nearest-rank p95 262.85 ms,
p99 492.94 ms. All noisy policies together took 0.964 s. Total normalized
prefix delivery took 1.45 ms flat and 93.12 ms through the subprocess peer.
These include local process overhead, exclude acquisition latency, and
provide no service throughput or memory guarantee. No independent basin
replication or confirmatory inference is claimed.
