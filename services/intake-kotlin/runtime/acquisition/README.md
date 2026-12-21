# Private acquisition smoke

Run `//services/intake-kotlin/runtime/acquisition:simulator_test`, `:jvm_test`
and `:native_test` through the pinned BuildBuddy Bazel configuration. Use
`--nocache_test_results --test_output=all` for the measurements. The two
image targets run independently with the same schedule and a fresh internal
Docker network. No ports are published.

## Evidence

The real non-root `--acquire` entrypoint receives a read-only profile and a
disposable worker key. A synthetic Gateway and HTTP feed share its loopback
namespace on separate ports. The peer validates each signed request, lease,
selected path, payload, receipt and content hash. It exercises a probe, denied
poll, forged response proof, two successive configurations of 32 sources, a
complete withdrawal, a redirect, absence, temporary failure, a simulated
expired lease at finish and successful recovery. The worker must complete
70 leases with exactly 65 confirmed captures. The peer accepts no duplicate
reads, forwarded control credentials or unexpected destinations.

| Family | Driver | Synthetic input | Leases | Confirmed captures |
| --- | --- | --- | ---: | ---: |
| Infrastructure | `http` | HTTP document and negative responses | 58 | 53 |
| Industrial | `opcua` | Read-only collector JSON with channel and measurement | 2 | 2 |
| Edge | `camera` | JPEG metadata projected to the expected capture descriptor | 2 | 2 |
| Earth | `geojson` | GeoJSON point feature | 2 | 2 |
| Transport | `rte` | Timestamped consumption record | 2 | 2 |
| Finance | `press` | JSON Feed 1.1 document | 2 | 2 |
| Plugin | `plugin` | Approved profile snapshot through the HTTP reader | 2 | 2 |

Slots 26 through 31 keep the same driver across both revisions. The worker
must preserve the exact bytes for each feed except the camera input, where
the fixture checks the independently specified projection and its digest.
All samples are local HTTP responses. The exercise covers neither an OPC UA
session nor a camera or plugin installation.

The existing Galadril instrumentation and Docker qualification helpers send
signals to the configured Collector, Mimir and Tempo. Grafana must return
the eight provisioned acquisition panels through its Mimir datasource.
The run checks a full route gauge followed by retirement, exact cumulative
events and outcomes by family, the absence of Bronze traffic, and 70 worker
traces in Tempo. Panels 41, 42, 43 and 47 must return all seven families.
Logs contain aggregate measurements only. Label and fixture checks detect
specific disclosure regressions and do not establish exhaustive redaction.

## Measurements and limits

The startup interval includes container launch through the first signed lease.
The peer reports nearest-rank p50, p95 and p99 wall time from lease issue to
receipt verification, including unsuccessful attempts. Throughput divides
leases by elapsed workload time through the post-withdrawal poll, including
the idle sampling window and retry delays. Docker stats sample worker CPU,
container memory and task count under a 768 MiB memory limit. These samples
do not establish a peak RSS, an allocation profile or a production capacity
limit. Compare repeated uncached runs on equivalent runners.

The fixture uses one worker, one synthetic authority and one loopback feed.
No production credentials, providers, hardware, TLS termination, Registry,
GOL decision, durable lease expiry, object storage, Kafka delivery or Vision
admission are exercised. A synthetic HTTP 409 leaves the finish unconfirmed.
The worker must report a retry and no authorization denial. Only the owning
Gateway can establish lease validity.

## Offline image inventory

The separate `:jvm_catalog_test` and `:native_catalog_test` targets run
`--verify-catalog` as the unprivileged OCI entrypoint with networking
disabled and no operator mounts. Each compares the observed runtime mode,
Camel version, resolved schemes, registered templates and accepted driver
families against the [reviewed matrix](../../../../platform/ingestion/catalog/README.md#runtime-inventory-and-qualification).
The probe accepts no additional arguments. It opens no deployment profile,
broker consumer or upstream reader. Run it independently of the signed peer
workload. An inventory match alone proves neither live authorization nor
successful transport.
