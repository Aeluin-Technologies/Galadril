# Bounded LI transfers for the public split-register pilot

The [development study](https://app.buildbuddy.io/invocation/e0ad315e-aacf-45a5-8a40-d0c7edbabbb7)
spent 165.183 of 199.922 seconds in the five LI channels. Its two
training steps took 3.144 seconds together. The trusted linker spent
148.469 CPU seconds in children, including context checks. These are
different clocks. The counters do not isolate process launch time.

## Frozen comparison

Use only the 100 previously exposed [development projections](../PROTOCOL.md).
Run three schedules, each in a fresh worker in the same networkless test.
Each worker receives comparison fields, layout and historical counts.
Keep the generator and eventual outcomes outside that process.

* Single runs 500 separate transfers, one per panel and LI channel.
* Grouped runs 50 transfers of 10 panels each, one channel at a time.
* Concurrent uses the same ten-panel cap, up to four independent
  transfers at a time, and the same output order.

Every schedule pays for one logistic fit on the original training data,
100 GOL role checks and 100 ESKG historical checks. Every transfer calls
the existing reader on the exact ordered roster. Never combine different
arms, pool estimates, merge identity populations or reuse results even
when projections happen to coincide. Each of the 12,000 requests retains
its three roots, sampler tape, 128 whole draws, five-state analytical
control, revision and complete LI/GOL proof. A ten-panel group reaches the
[existing 240-booking limit](../../../../platform/amarth/tests/population/register.rs).
Reject a larger request before scoring. The common study object prevents
accidental cross-run grouping in this public single-permission fixture.
It grants no authority. No production authorization path is exercised.

One failed exchange invalidates its whole group. Never publish a partial
group, substitute a later attempt or silently drop a request. Separate
groups retain separate temporary directories. The acceptance gate checks
the entire original framed wire stream and ordered receipts, including
the pre-outcome source identities. A change to either digest invalidates
the result and requires investigation.

| Original artifact | SHA-256 |
| --- | --- |
| projected.jsonl | `09d2f6a893dc593fb3ed75ffa904af02f6653a3c119d0e047cab9d1d0f1cb184` |
| model.json | `1eb4ad3d76d6dd0cb293e5d40f35cde919681a9ba2ea4207497a3fa521460956` |
| wires.bin | `1a70729848c44f29f2c8b29e0aae2d57b570e4015c8c64f1dfee26386c16c9ba` |
| receipts.jsonl | `8cab99feef172e0ff0bbe62c4e8206dc3a671dbecc0234e2890a17a7a216c72b` |

## Reproduction and limits

Run the following on an authorized BuildBuddy Linux runner with the
checked-in Firecracker profile. Record execution worker limits separately
from scheduling requests. All numerical library thread caps are one.

```sh
bazel test --config=ci --config=ci-test --nocache_test_results \
  --noremote_local_fallback --strategy=TestRunner=remote \
  //benchmarks/science/cooperation/batching:contract_test \
  //benchmarks/science/cooperation/batching:development
```

Record outer wall time, worker CPU and cumulative subprocess CPU, peak
worker and largest child RSS, training, context and ten-panel group
durations. Neither maximum captures simultaneous RSS. Retain all
failures. Measure from already projected input to archived and checked
LI evidence. The flat model, Amarth estimation, grading, live persistence
and authorization are outside this comparison. The scheduling order is
fixed. Treat the ten consecutive groups as descriptive paired timing
samples from one worker. Throughput cannot establish a change to causal
accuracy or production capacity.

## Failure boundary

The equivalence claim concerns successful runs only. The original linker
can return per-arm refusals and continue. This fixture stops on failure.
It cancels queued jobs where possible and joins active transfers before
reporting a group error. A failed worker or verification emits mode,
exception class, elapsed wall time and reaped child CPU. Where available,
the group journal adds completed durations and failed arm classes. A
hard deadline kills the worker's dedicated process group and waits for
the direct child. It can leave the last journal entry incomplete or
absent and undercount unreaped descendant CPU. No partial scientific
archive is exported on dispatch or verification failure.

Framing is specific to the frozen archive. A future valid binary payload
containing a subsequent header marker could be refused. Generalization
requires offsets from the original reader.

[Measured successful runs and limitations](RESULTS.md)
