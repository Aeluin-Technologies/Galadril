# Does the sealed result survive separate execution?

**Yes, on both disclosed cohorts.** The [split execution](SEPARATION.md)
reproduced every ordered pre-outcome score, every refusal and both
returned estimates on each supported table. It was slower in both runs.
These are the same 300 environments as before. The earlier validation
failure and the separate [replication verdict](DECISION_RESULTS.md) stand.

## Release record

Both stages used signed assembly
`61f3a9b5413ed40c06d721b519ee380b34ff8844`, tree
`82cddfd028a2a010414da779a70bdc84217754fd`, with exactly one extra
binary input per run. Both links finished before the
[release record](../../../docs/src/science/amarth/ledger/cooperation-release.json)
was signed at `ef5ae3958874996202b1558faa1e14e0968051e6`.
The last link completed at 10:55:00.019 UTC on 2026-12-29, the commit
time is 10:56:55 and the first fit began at 10:57:27.408. Both fit
commands carried the checkpoint SHA-256
`75c3454e94f851ea62082b1df17a1ed243b2bcc4cae9cb129010d445f777f4c1`.

The blind preflight checked the models, projections, complete receipt
and wire hashes and every selector score. The linkage inspector and
post-release reader checked the 36,000 individual LI records.
The ordered join then reproduced each historical packet byte-for-byte.
Both runs listed 48 science entries in linkage and 46 in estimation.
The second verifier checked command suffixes, source trees, runfiles,
terminal labels, timings, order, model surfaces and packet commitments.
The first portion of the development fit runner log was unavailable.
Its emitted tree, full Bazel command and child match the submission
and parent receipt. Signed Git times and BuildBuddy times are separate
observations. The checkpoint uses the coordinator's signature. It is
not an independently enforced authorization service.

| Cohort | Link runner | Fit runner | Supported | No overlap | Tie | Largest error against direct arithmetic |
|---|---|---|---:|---:|---:|---:|
| Development | [100 panels](https://app.buildbuddy.io/invocation/bc511647-569f-441d-bf14-1893c77ce99c) | [3,200 slots](https://app.buildbuddy.io/invocation/1b436205-1954-4a58-80a5-9d446f1153dc) | 2,855 | 319 | 26 | 1.12e-15 or less |
| Validation | [200 panels](https://app.buildbuddy.io/invocation/3dfdd6e9-a5ac-4e96-88ef-901819ad3fea) | [6,400 slots](https://app.buildbuddy.io/invocation/8765792b-3a39-4ced-81f1-d696fdaa617a) | 5,368 | 995 | 37 | 1.78e-15 or less |

No failure was dropped. All 16,446 Amarth and direct DoWhy estimates
match their historical binary64 values exactly. Direct arithmetic is a
separate check, with the original 1e-9 tolerance. The eight policies,
their equal-information controls and the remaining ablations use the
same packets and ceilings. Applying the same roles and historical
source via flat or typed delivery still yields zero G and E effects by
construction. This rules out a gain from representation alone here.
The [finite-chain audit](FINITE_RESULTS.md) examines L separately.

| Fit | Test child | Input tree | Manifest SHA-256 |
|---|---|---|---|
| Development | [bf293bf8](https://app.buildbuddy.io/invocation/bf293bf8-ff57-4d78-8d85-ac2cefb95cde) | `61ec0d6ae24b54ef3a157251b1d7de5e56f66b74` | `bea6ef2ee81303b2ab101d6fed35be0e2145df8abc265d6a31c6aa7a55dc3a33` |
| Validation | [dad2a3c3](https://app.buildbuddy.io/invocation/dad2a3c3-4ee9-4455-818f-1df37a75fdd8) | `88b18b1c27a5622014db108d6d0a442ea1555aae` | `6409c5bc722e159cceb8288e78b2529c83400544bdebc104cf1425a13278506d` |

## Measured costs

| Seconds | Development | Validation |
|---|---:|---:|
| Original controller | 99.999 | 207.703 |
| Split link | 131.299 | 194.389 |
| Split fit | 87.867 | 133.072 |
| Split sum | 219.166 | 327.461 |
| Original → split LI time within preparation | 18.721 → 114.312 | 44.641 → 174.207 |
| Original → split CPU subtotal | 232.545 → 425.087 | 370.109 → 514.224 |
| Individual fit process wall median / p95 / p99 | 21.544 / 50.274 / 50.481 | 34.793 / 65.925 / 65.995 |
| Offline packet join, outside the two controllers | 0.427 | 0.843 |

Each process is charged the entire link cost in addition to its own
clock. The percentiles above describe 32 heterogeneous process totals
before that charge. Do not sum their overlapping waits. The two
controller clocks exclude transport, queueing, human review and external
verification. The original controller includes grading. Resource
reservations and local ceilings were identical across selectors.
Actual consumption was unequal. These single observations cannot
attribute the extra time to isolation itself or establish production
latencies. A separate earlier control took 124.631 and 242.400 seconds.

## Failed and negative controls

The [initial test](https://app.buildbuddy.io/invocation/9d1180a7-3453-4a2c-b5d3-59c92a0fbdd3)
failed before implementation. The [first runfile probe](https://app.buildbuddy.io/invocation/441f064a-570b-4b39-b509-c881aae1702e)
and [inventory inspection](https://app.buildbuddy.io/invocation/a69a6041-7159-4bcc-b94b-22ff96ad3337)
exposed an early refusal caused by omitted Python launcher entries.
With those names explicitly enumerated, the
[negative control](https://app.buildbuddy.io/invocation/54bcaa8d-0480-46eb-99bb-e50f713e097d)
still fails the two invalid inputs at the intended stage. Its two unit
targets passed. [Entry-point tests](https://app.buildbuddy.io/invocation/cfdf8117-b0a4-41b5-8769-08ff423c2601)
use synthetic packets and replace provider processes. They exercise
dispatch and publication failure handling without admitting any
additional input to either benchmark. No scientific action was retried.

The runner has the public source tree. Runtime inspection starts after
Python imports and is restricted to the science subtree. Historical
training remains visible. This retrospective replay provides no
attestation of operator independence, erasure or secrecy of new data.
The donor family stays closed.
