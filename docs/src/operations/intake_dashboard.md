# Diagnosing source acquisition and Bronze delivery in Grafana

Open **Galadril / Intake / Streaming** at `/d/galadril-intake`. The
[provisioned dashboard](../../../infrastructure/observability/dashboards/services/intake.json)
uses the existing Mimir, Tempo, Loki and optional Pyroscope data sources.
Select the incident window first. Compare JVM and Native only across
equivalent loads, cohorts and deployment environments. The Rust SDK on this
resource belongs to the private binding. It reports consumer processing and
object spans for the same workload.

## From a source to Gateway

Start with **Source acquisition** and **Source recovery and delivery**.
These panels aggregate workers by engine and use only the closed
[Weaver dimensions](../../../platform/telemetry/contracts/registry/intake.yaml).
For an individual source, check its authorized status in Studio. The
dashboard cannot identify a tenant, a connection or a provider.

| Question | Panels | Interpretation and next check |
| --- | --- | --- |
| Are workers running the desired routes? | 40 | Compare active, pending, suspended and failed route counts across workers. A replica handover can change the total. Check the desired source state and worker leases before restarting a worker. |
| Has a connector slowed down? | 41–43 | Compare cumulative timed attempts, attempts per second and estimated P95 by family. These include failed attempts. A single slow attempt can appear in the count before there are enough samples for a rate. |
| Is recovery blocked? | 45–46 | Compare retries and errors with successful polls after disconnection. Saturation means all 32 desired slots were in use. Check subsequent Gateway acknowledgements. |
| Did Gateway accept the capture? | 47–48 | Separate worker admission from a Gateway acknowledgement (`delivered`). A probe tests connectivity without ingestion. Inspect denials, rejections and failures alongside the protected journal. The same attempt can also contribute to panel 45. |

Panel 40 sums `galadril.intake.connector.routes` gauges. Panels 41–43
and 45 use the `galadril.intake.connector.duration` histogram. Panels
46–48 split the `galadril.intake.connector.events` counter by event.
An event can be absent until the first occurrence. Check which events
the deployed adapter supports before interpreting a gap. A family label
alone gives no evidence that a specific connector has been qualified.
The worker retires suspended routes, so its suspended gauge stays zero.
An unconfirmed finish counts as a retry and failure. The worker cannot
infer a denial from an unsigned HTTP error. The admitted event counts
a leased attempt and delivered counts an acknowledged capture, including
an idempotent retry. Confirm final delivery separately in Vision.

## From Gateway through Bronze to Vision

| Question | Panels | Interpretation and next check |
| --- | --- | --- |
| Did delivery stall before offset commit? | 25–26, 38 | Compare the Bronze route rate and estimated P95 with Kafka commit outcomes. A terminal refusal can complete a route. Check the broker offset and Gateway journal before replaying. |
| Which component slowed down? | 27–28 | Compare notification decoding, S3 inspection, Registry resolution, whole-object preparation and Kafka sends. One notification can describe multiple objects. One prepared batch can cause many sends. |
| Did admission fail or did a dependency stop responding? | 30–33 | Separate a denied grant from a rejected batch. Inspect `read` and `reserve` before `reject` or `complete` receipts. Check Gateway and Registry if latency rises. A retry outcome indicates unresolved work. Only durable state and offset progress establish recovery. |
| Is the process channel slow? | 35–36 | Check startup handshakes and signed frame transfers. Transfer time includes signing, encoding, pipe I/O and decoding. Compare with Kafka publish time to distinguish the private Rust channel from broker backpressure. |
| Is managed memory increasing? | 37 | Check used and committed heap in bytes per engine. Each line shows the largest current value among visible instances. The two maxima may describe different instances. Compare with container measurements for the Rust process, native allocations and page cache. |

Use the existing traces row to inspect a sampled causal path. An absent
span can reflect sampling or exporter loss. Never infer authorization or
data lineage from a trace, histogram or log. Use the protected admission
journal and Vision evidence for those decisions.

## Reading the signals

The [Collector](../../../infrastructure/observability/otel-collector.yaml)
receives OTLP and writes metrics to Mimir. The panels select
`service_name="galadril-intake"` and the bounded `galadril_intake_engine`
values `jvm` and `native`. Operations and outcomes come from the
[Weaver definitions](../../../platform/telemetry/contracts/registry/).
The dashboard adds no scrape endpoints, user variables or dimensions for
tenants, credentials, object keys, endpoint URIs or individual processors.

- Use the count of each duration histogram for throughput. Apply
  `rate` to each counter before combining replicas. For latency, combine
  bucket rates by upper bound and the displayed dimensions before computing
  the quantile. Low traffic makes estimates imprecise. Percentiles from
  separate stages cannot be added or subtracted to recover another stage.
- Panels 32, 33, 35, 41 and 45–48 display cumulative counts. A denial, a retry
  just before shutdown or a handshake can have only one sample. A rate
  would miss that signal. Restarts and changes in visible replicas can
  reset the totals. Panels 37 and 40 use gauges. These panels can show data
  from a single export.
- A blank series means insufficient evidence. A new counter may need
  another export for a rate, and an idle histogram has no defined P95.
  Check Observability Health, Collector queue pressure and Mimir ingestion
  before interpreting missing measurements as an Intake outage. Check
  sample timestamps because Mimir can still return a previous value during
  a brief interruption. An exporter can lose samples during shutdown.

## Design references

[Apache Camel Context View 16764](https://grafana.com/grafana/dashboards/16764-apache-camel-context-view/)
organizes investigation around context, route and processor throughput
and execution time. Intake keeps the existing message overview and adds
one fixed Bronze route and a finite set of processor operations. This
avoids exporting broker addresses or relying on Kubernetes scrape labels.
[JVM Micrometer 4701](https://grafana.com/grafana/dashboards/4701-jvm-micrometer/)
distinguishes JVM memory from process memory. The runtime view compares
only the managed heap gauges common to the two engines. JVM-specific
memory pools and GC metrics would make the comparison asymmetric.
All panels use local Galadril templates and the existing dashboard UID.
