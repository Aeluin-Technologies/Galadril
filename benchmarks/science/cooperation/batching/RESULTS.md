# Public split-register timing evidence

Both BuildBuddy invocations passed the contract and development targets.
The frozen [protocol and artifact hashes](README.md) apply. The model,
receipts and all 53,522,621 bytes of framed proof agreed across schedules.
The retained projection, model, proof and receipt hashes also matched the
original public pilot on independent rehashing.

| Profile | CPU reported in guest | BuildBuddy |
| --- | --- | --- |
| Cargo test unoptimized | AMD EPYC | [default](https://app.buildbuddy.io/invocation/d87dabb0-b23f-402b-b98f-466a56b3a237) |
| Cargo test optimized | Intel Xeon 2.70 GHz | [optimized](https://app.buildbuddy.io/invocation/544ca7ae-46b6-4be8-bde8-157bd785bea9) |

Both runs used base `516a95ade48c9ce3acb9ce824c6552a1f478a0b8`, patched
tree `6d337611d1571375dc48f4a646b936fe25a2f14d` and package revision
`2d6f7b6a15cf88eef659cc4798af50fc1ee3644a`. This predates the journal
and session supervision change. Both observed Linux 6.18.57, affinity
11 CPUs, VM memory 34,439,240 KiB and no visible CPU quota value. The
optimized rerun added the following flags to the README command.
Cargo logs confirmed the respective test profiles.

```sh
--action_env=CARGO_PROFILE_TEST_OPT_LEVEL=2 \
--action_env=CARGO_PROFILE_TEST_DEBUG_ASSERTIONS=true \
--action_env=CARGO_PROFILE_TEST_OVERFLOW_CHECKS=true
```

## Within-worker comparisons

Each row measures 12,000 requests. Checked wall time adds outer worker
wall and verifier durations. CPU covers the worker and reaped descendants
exactly once, excluding the controller. Solve sums the ten group solve
durations including request generation and decoding. Training is already
included in checked wall time. All durations are seconds.

| Profile | Schedule | Checked wall | CPU | Training | Solve | Requests/s |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Default | Single | 129.310 | 116.173 | 7.077 | 119.406 | 92.8 |
| Default | Grouped | 102.955 | 101.485 | 1.039 | 99.821 | 116.6 |
| Default | Concurrent | 45.867 | 108.140 | 0.723 | 43.401 | 261.6 |
| Optimized | Single | 31.080 | 24.783 | 5.949 | 23.396 | 386.1 |
| Optimized | Grouped | 20.778 | 19.330 | 0.905 | 18.311 | 577.5 |
| Optimized | Concurrent | 11.428 | 22.512 | 1.014 | 8.754 | 1,050.1 |

Group durations include context checks, solve and archiving. With ten
groups per row, nearest-rank p95 and p99 both equal the maximum. These
are descriptive group statistics. Individual-request tails remain unknown.

| Profile | Schedule | Group p50 s | Group max s | Worker peak MiB | Largest child MiB |
| --- | --- | ---: | ---: | ---: | ---: |
| Default | Single | 11.666 | 15.048 | 184.93 | 184.93 |
| Default | Grouped | 9.951 | 11.139 | 173.20 | 173.20 |
| Default | Concurrent | 4.437 | 4.745 | 178.84 | 178.82 |
| Optimized | Single | 2.245 | 3.370 | 185.09 | 185.09 |
| Optimized | Grouped | 1.876 | 2.175 | 173.47 | 173.47 |
| Optimized | Concurrent | 0.988 | 1.187 | 178.54 | 178.54 |

Concurrent checked throughput reached 2.82× and 2.72× the respective
single controls. Grouped used the least CPU. Concurrent used 6.6% and
16.5% more CPU than grouped. Peak RSS values omit simultaneous aggregate
memory. The first schedule paid substantially more for training, so
fixed ordering and warm-up confound the full wall ratios. Solve time
also fell in both runs. The CPU models differ across profiles, preventing
isolation of a compiler effect. These observations concern successful
public LI archive production only. No scientific superiority, equivalent
failure behavior or live deployment capacity follows.
