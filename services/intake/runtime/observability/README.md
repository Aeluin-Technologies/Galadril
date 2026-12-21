# Bronze admission and load qualification

Run the focused Bazel targets `:probe_test`, `:report_test`, `:jvm_test` and `:native_test`
with the CI configuration on BuildBuddy. Include `--nocache_test_results`
and `--test_output=all` for repeated measurements. Compare the same revision,
runner class and container limits. Each image gets its own fresh internal
Docker network and volume state. The workflow publishes no ports.

## Scope

The OCI entrypoint first transfers a single Redpanda partition between two
replicas, commits through a Collector outage and proves OTLP recovery with
real RustFS reads. With the Collector online it also requires offset progress
while Mimir, Tempo and Grafana are suspended for a full export interval.
The Grafana probe runs the provisioned dashboard queries
and verifies the W3C chain through Tempo. Empty vectors for the permit and
transfer panels at this stage ensure that a retired object needs no grant.

The next consumer uses the same group and offset. A test-only process shares
its loopback namespace to serve the authenticated Gateway permit protocol and
a pinned Registry publication over gRPC. The peer validates evidence against
actual RustFS PUT results and scripts decisions for known CSV objects.
The real worker verifies projection continuity, signs and publishes frames,
waits for acknowledgments, settles its object receipts and commits offsets.
A separate Vision test executable reads the complete broker partition using
the packaged schemas, delivery key and ingress decoder. It verifies all
82 observations and rejects missing, duplicate or unapproved data.

Two warm-up groups cover successful, denied and malformed objects before
and during a Loki interruption. Check the first three complete Tempo responses
for one dispatch, one broker consumer and one object span in order, including
the upstream parent. Inspect events and attributes for private canaries. A
duplicate measurement for an operation and outcome fails the comparison.
A final Gateway 503 leaves a two-object
notification at offset 51, even though its sibling received an explicit
denial. The worker must exit with status 1. Grafana must return positive
data on panels 30–33 and 36 and find the unsettled notification warning
in Loki after recovery. A new consumer replays the same notification with
a fresh attempt and advances to offset 52. The test snapshots the authority
journal before relaunch and cross-checks both siblings on either side of
the restart. The worker fixture separately checks all 70 acquisition traces.

The permit peer and immutable publication are synthetic. The test exercises
the client's real admission and delivery protocol. It cannot certify live
Gateway policy, Registry persistence, Vision execution, journal durability
or an end-to-end authorization decision.

## Measurement boundaries

- Startup spans Docker launch to a stable one-member assignment with the
  previous offset, sampled once a second. Image loading and initial preview
  checks are outside that interval.
- The burst sends 38 notifications with two frames each. A 1.5-second delay
  in the first read grant creates backpressure. Queue depth is the difference
  between the acknowledged input end offset and the group's committed offset
  immediately after production. This measures one finite backlog.
- Frames per second covers producer launch through the peer's last publication
  receipt request, including the forced stall. The nearest-rank p50, p95 and
  p99 cover 37 ordinary read-to-receipt intervals in milliseconds. They omit
  the deliberately delayed object, producer queueing and Kafka offset commit.
- A network-isolated observer samples Linux process counters every 100 ms.
  CPU seconds sum user and system ticks for the consumer and its Rust child
  over samples bracketing the burst. Peak sampled RSS adds their resident
  pages and can count shared pages twice. The sampler excludes the peer,
  broker, verifier and observability services. A missing boundary sample
  or a sampling gap over one second invalidates the report. These short
  runs do not establish sustainable throughput or
  an allocation profile.
