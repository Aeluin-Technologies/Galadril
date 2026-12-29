# Cost of exact predecessor reuse

The [BuildBuddy execution](https://app.buildbuddy.io/invocation/ad76a0b1-5cc5-408b-a9fd-28a0ceeca23f)
passed both contract tests and the [frozen profile](README.md) with
test-result caching disabled. The base was
`516a95ade48c9ce3acb9ce824c6552a1f478a0b8` with patched tree
`e869eb108c4d9ce8590ae8fb8a06a9af4d906130`. All five package blobs
match commit `07c8877c24d4977abc0c42beeac091157af9406e`. The joint tree
also contains a separate mediation package. No production service ran.

For each of 100 seeds all five reports matched byte for byte between
strategies, including one latent backdoor refusal per report. The output
digests also matched across thread counts. A chain occupied 51,766 to
51,815 bytes of report JSON. First use after imports took 109.0 ms on
seed 100 with retention. The high-water mark was 328,396 KiB for the
whole process. This cannot distinguish memory between strategies.

## Finite batches of four chains

Wall milliseconds include queueing. CPU milliseconds are process time
per chain. Throughput divides 100 chains by the sum of 25 batch wall
times. Each row incurred ten transition replays per chain.

| Threads | History | Study calls | Wall p50 | p95 | p99 | Queue p50 | Service p50 | CPU | Chains/s |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | Rebuild | 1,500 | 789.8 | 1,271.0 | 1,413.4 | 489.8 | 300.8 | 301.9 | 3.28 |
| 1 | Retain | 500 | 259.3 | 473.5 | 526.4 | 141.0 | 106.5 | 106.6 | 9.25 |
| 4 | Rebuild | 1,500 | 1,403.7 | 1,862.9 | 1,987.7 | 6.4 | 1,399.2 | 373.1 | 2.65 |
| 4 | Retain | 500 | 475.4 | 627.1 | 666.7 | 6.3 | 469.9 | 127.7 | 7.67 |

Retention improved throughput in all 25 paired batches at each thread
count. The throughput ratios were 2.818 [2.710, 2.931] and 2.901
[2.755, 3.063], respectively. CPU reductions were 64.7% [63.4%, 66.0%]
and 65.8% [64.3%, 67.4%]. These exploratory 95% intervals describe
within-worker batch variation. They assume exchangeable batches and
exclude between-host variation. They cannot establish production gains.

Reproduce by pairing on the batch index. For each thread count t start
with s = 420001 + t. Draw 10,000 bootstrap samples of 25 paired batches
with replacement. For every draw update s = (1664525 s + 1013904223)
modulo 2^32 and select floor(25 s / 2^32). Keep the stream continuous.
Compute total rebuild wall divided by total retain wall and one minus
total retain CPU divided by total rebuild CPU. Take order statistics
250 and 9,750 in each sorted set of 10,000 values.

## Attribution and negative controls

With one thread, median elapsed milliseconds by depth 0 through 4 were
19.95, 39.45, 60.00, 79.35, 100.27 for reconstruction and
19.57, 20.62, 21.15, 22.35, 22.71 for retention. At depth four the
median verification costs were 3.63 and 3.53 ms. Retaining a prefix
avoids repeated fitting while continuing to pay for validation. This
is a comparison against deliberate reconstruction. The current public
API already accepts a predecessor. The result gives no estimate of the
incremental benefit over an installed service.

Four threads reduced queue delay but decreased throughput by 19.4%
for reconstruction and 17.0% for retention. This exceeds the 10%
regression threshold. The one-thread pool ran first. This run alone
cannot attribute the loss to a particular lock or runtime. Avoid a
thread-count increase on this evidence.

## Reproduction limits

Linux on AMD EPYC 9755, four CPUs in the affinity mask, visible cgroup
quota 3,000,000 per 100,000 microseconds and 45 GiB memory ceiling.
This differs from the requested eight vCPUs and 32 GiB. Keep this run
outside the reference hardware series. Python 3.13.13, DoWhy 0.14,
NetworkX 3.7, NumPy 2.5.4, pandas 3.1.0, Pydantic 2.14.1. Upstream
DoWhy warnings remain in the test log. Preserve the private test
outputs under their original names and SHA-256 digests.

| File | SHA-256 |
| --- | --- |
| chains-1.jsonl | `962c7e896ebd386b952e691c51c0c84a89462265910c64fec0bd4aec2e3a0d13` |
| chains-4.jsonl | `79962e09e03ef523ca54c7f9fc0d43a4096cc75df0f2d9f9286c7eeabdb34347` |
| first-use.json | `f1dfd7f1697420243d1296d3386a7cd88443537f39f14147e4b3298c48602691` |
| summary.json | `f247f4372631913b460054c23655daa19cb68147c23e8baeabc27f2a7aae1ef0` |
| worker.json | `a8e4c856c8f8720938d3c7d9dfa0fdd7fede7e665cdc8d251a2b18d2572bca0a` |

## Follow-up with separate processes

The [second execution](https://app.buildbuddy.io/invocation/506124f6-85b1-45c7-917d-fbd91c3b1610)
passed all three package targets. It used the same base with patched
tree `f9155af2e16353c827e66a9078af8b681e2e6ceb`. The package matches
`7666f2d96707fa965023ec5b5418759f201c5927`. All 520 report digests,
byte counts and seeds agreed for the [follow-up](README.md#follow-up-to-the-thread-regression).
The first batch ran on the single thread first. Linux AMD EPYC 9575F
exposed **three** CPUs by affinity, with a visible cgroup quota of
30 CPUs and a memory ceiling of 45 GiB. Keep this comparison separate
from the first run and the reference hardware series.

| Schedule | First batch ms | Setup + shutdown ms | Warm batch p50 / p95 / p99 ms | Warm chains/s | All chains/s | CPU s |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| One thread | 315.4 | 0.3 | 295.1 / 366.5 / 433.9 | 13.18 | 13.16 | 7.86 |
| Four spawned processes | 1,863.0 | 796.9 | 147.6 / 162.7 / 301.3 | 25.93 | 15.96 | 15.90 |

Four processes won 24 of 25 warm batches. The paired warm throughput
ratio was 1.968 [1.793, 2.119] using the procedure above with starting
state 420005. Including initial dispatch, transfers and shutdown, the
ratio fell to 1.213. Neither startup nor shutdown was independently
repeated. CPU time grew by a factor of 2.024. The client peak was
326,460 KiB. Four spawned workers each recorded 324,412 to 324,668
KiB. Adding the five peaks gives 1,624,876 KiB, with unknown overlap
and helper costs. No simultaneous peak follows from this sum.
The throughput increase comes at a substantial resource cost. Keep
the process pool confined to this experiment.

| File | SHA-256 |
| --- | --- |
| deliveries.jsonl | `8db8fb733f1ce8124220f221f2754de856eec77e6df82142c5aa3a5dce7b8364` |
| parallel.json | `392fe3fd2fc7569c9c9c73e363f1c3d65b265558dd220e4e275d7f033f13bbab` |
| worker.json | `5008393aa3b8a032f5b0b58db9ecccd3139d20cb01935282e80d77b4709158b0` |
