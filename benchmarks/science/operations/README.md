# Operational trial evidence

Use this reader **only in an isolated qualification environment**. The report
covers all instances visible to the Grafana service account. It cannot
establish tenant isolation, payload correctness or individual message latency.
The [isolation harness](../isolation/) owns per-tenant probes. Keep run hashes,
sentinels, timings and private deployment records in the restricted evidence
store. Never add those dimensions to OTLP.

## Procedure

1. Record the deployment revision, hardware and quotas, service replica counts,
   worker pools, runtime, warm-up, cache state, source projections, batch sizes
   and seeds. Verify clock synchronization and the selected engine. Reserve
   matching contiguous UTC windows for solo, overlapping, interrupted and
   resumed loads, plus a no-load control. Keep recovery and warm-up separate.
   Prefer several minutes per window to cover multiple samples of the 30 s
   Ray scrape. Use independent duplicate runs to estimate variation.
2. On the operator's private machine bind an authenticated tunnel to the
   existing Grafana on loopback port 13000. Verify ownership before injecting
   a short-lived, read-only Grafana service account token in
   `GRAFANA_VIEWER_TOKEN`. Use a private client with no untrusted local
   users. Do not send tokens to Bazel runners or CI. Build first without
   credentials. After ingestion has caught up, run the **local binary** with
   completed UTC epoch seconds, then revoke the token and close the tunnel.

```sh
bazel build //benchmarks/science/operations:observe
# Provision the operator token out of band after building.
umask 077
bazel-bin/benchmarks/science/operations/observe "$START" "$END" jvm >trial.json
```

3. Archive the versioned report alongside the exact code revision, the
   query-set digest, deployment and run ledger. The fixed requests target the
   Grafana Mimir proxy, using the same UID as the
   [Intake probe](../../../services/intake/runtime/observability/probe.py).
   Requests ignore ambient proxies and reject redirects. Credentials, dynamic
   labels and upstream message bodies are never copied into the report.
   Exit 2 means partial evidence. Absent vectors, invalid or partial responses,
   denied access, service failures, deadline exhaustion and untested queries
   remain distinct. A zero is recorded only when explicitly sampled.
   A complete report means usable aggregate samples, not a successful trial.

## What to compare

| Question | Existing source | Interpretation and gaps |
| --- | --- | --- |
| Do attempts slow under concurrent traffic? | [Intake](../../../infrastructure/observability/dashboards/services/intake.json) connector and route histograms | Compare rates and p50/p95/p99 in seconds with matching outcomes and workload mixes. Histograms pool all attempts in one engine. Attempt rate is not row throughput. |
| Is the connector saturated or recovering? | Intake connector events | Compare saturation, reconnect, failed and delivered rates around disturbances. Require fresh authorized delivery receipts and cursor continuity to prove recovery. Missing events do not prove zero errors. |
| Where does Vision spend time? | [Vision](../../../infrastructure/observability/dashboards/services/vision.json) step histogram and [Weaver](../../../platform/telemetry/contracts/registry/operations.yaml) Ray round-trip phase | Round trip includes dispatch, queue, execution and return. Do not subtract quantiles. The [Python instruments](../../../platform/vision/src/galadril_vision/telemetry/metrics.py) are instantiated in tests. No active runtime invocation of that recorder was established during the source audit. Expect gaps until live emission is demonstrated. |
| Is compute under pressure? | [Collector](../../../infrastructure/observability/otel-collector.yaml) and [Ray dashboard](../../../infrastructure/observability/dashboards/services/kafka-ray.json) | Compare peak individual series, task activity, completion/failure rates and Vision mean CPU cores. Ray CPU uses its original exporter units. Separate node memory from cgroup usage. Peak single series is neither cluster peak nor a time-aligned total. The Ray allowlist lacks queue depth. Intake heap excludes native allocations and Rust, so obtain CPU and total RSS from the isolated workload sampler where available. |

The reader uses one instant query per aggregate at the common end timestamp.
Rates and quantiles are PromQL estimates over the open-left range. Samples
may miss short spikes and counter resets. Inspect scrape health and retention
before interpreting results. A telemetry outage alone cannot distinguish
failed processing from missing observations. Validate recovery independently
against durable state, authorization evidence and authenticated Studio reads.
The reader has no fault-injection privileges and starts no services.

## Validation

`//benchmarks/science/operations:operations_test` uses HTTP fixtures only.
It checks bounded ranges, denial, redaction, labels, timestamp mismatch,
duplicate series, non-finite values and redirects. A real query and a
comparison against independent workload evidence remain deployment checks.

## Compare the two disposable schedules

Retain the two original Bazel `test.log` files on the private coordinator.
Verify each digest against the authenticated BuildBuddy action. Check the
target, build revision, analysis window, test result and browser evidence
separately before interpreting a pair. Always select the same window and
volume. For example, compare the two pilot actions to one another.

```sh
umask 077
PYTHONPATH="$PWD/benchmarks" uv run --offline --no-sync python -m science.operations.compare \
  < "$work/local.log" 3< "$work/ray.log" > "$work/comparison.json"
```

The [reader](pair.py) consumes Local on standard input and managed Ray on
descriptor 3. It requires the seven ordered resource windows, the expected
eleven deliveries and matching generations, offsets, row counts, byte counts
and transport digests by lane and phase. A malformed record, incomplete
schedule or mismatch returns status 2. Timing runs through verified analytics.
A later Studio failure leaves the timing evidence usable while failing the
overall test. The reader cannot authenticate a log, prove an access decision,
or identify the configured lookback from a transport digest.

The mean, median and maximum pool eleven different workloads. Do not treat
their maxima as tail estimates. The cgroup totals omit the restart window
for every role. Missing deltas remain null. Sampled peaks can miss short
spikes. The count outside the final quarter hour is null for old logs
without the database comparison. A zero is meaningful only for the events
actually selected in those runs. The private report drops source hashes,
identifiers, unrelated log text and event content.

For paired phases both activation-to-analytics intervals lie within the
same monotonic resource window. Subtract its duration from the sum of the
two intervals and clamp at zero. This bounds client overlap from below,
including time spent awaiting results. A zero lower bound is inconclusive.
Positive overlap does not imply simultaneous execution on the same core.
