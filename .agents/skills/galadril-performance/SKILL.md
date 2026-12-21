---
name: galadril-performance
description: >-
  Use for measured latency, throughput, memory, allocations, concurrency, frontend responsiveness, analytics and Ray resource optimization.
metadata:
  version: "2.0.0"
---

# Performance

Follow the closest `AGENTS.md` and the [contract map](../../references/GALADRIL_CONTRACTS.md). Use this as a conditional workflow, not an override of repository policy. Verify the current checkout; distinguish existing contracts from target architecture. Do not install dependencies, configure external tools, publish or send private data without authorization.

1. Define workload, baseline, success metric and correctness oracle. Record hardware, versions, revision, inputs, tenant mix, concurrency, warm/cold cache, repetitions and workload representativeness.
2. Measure p50/p95/p99, throughput, queue latency, peak/steady RSS, CPU/GPU, allocation/copy or GC as relevant. For browser work measure interaction-to-paint, long tasks, rendering, frame distribution, layout shifts, memory and remount/KeepAlive cycles. Do not treat theoretical frame budget as measured time.
3. Attribute bottlenecks using traces/profilers and source inspection. Separate I/O, compute, admission, serialization, data conversion (Arrow→rows), layout/paint, contention, model startup and queueing. Compare the same work and semantic result, not isolated serializer microbenchmarks alone.
4. Apply a small structural remedy: bounded queues, ownership/borrowing, batching, backpressure, coalescing, query pruning or rendering only affected widgets. Keep authorization, revision pinning, correctness and fairness intact; avoid speculative caches or dependency churn.
5. Repeat under equivalent conditions with uncached correctness checks. Report variance and workload caveats; identify regressions, cold/warm differences and resource ceilings. A missing profiler/benchmark is a blocker, not a gain.
6. Deliver before/after, commands, attribution, correctness evidence and rollback criteria. Use observability for operational signals rather than pretending instrumentation proves performance.

For [Intake](../../../services/intake/AGENTS.md), compare JVM and Native only after matching outputs, admission, telemetry and settlement. Include binding CPU and sampled RSS. Record latency, throughput, saturation and measurement windows. Distinguish finite backlog from sustained capacity. Separate startup, JVM warm-up, GC and steady-state throughput. Test slow sinks and cancellation.

Measure [acquisition](../../../services/intake/runtime/acquisition/README.md) separately under route churn, withdrawal and slow reads. Record workload, lease outcomes, latency, CPU and memory per image. Identify synthetic peers explicitly.

## Load on demand

- [CONCURRENCY.md](../../references/CONCURRENCY.md)
- [VERIFICATION.md](../../references/engineering/VERIFICATION.md)
- [INTERACTIONS.md](../../references/design/INTERACTIONS.md)
- [QUERY_EXECUTION.md](../../references/analytics/QUERY_EXECUTION.md)
