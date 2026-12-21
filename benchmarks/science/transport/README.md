# Replay one authorized observation projection

This package has two distinct uses. A private peer can serve the currently
authorized batch to a deployed worker. A standalone experiment tests the
actual JVM routes and reader implementations with disposable peers and a
synthetic control fixture. Only the deployed path can generate a capture
receipt. Neither a digest nor fixture output qualifies end-to-end ingestion.

## Input and recovery

Give the publisher one isolated tenant, recording and split at a time.
Mount only prevalidated observation projections. Keep locks, labels,
graph data, failure names, local identifier maps and timestamps omitted by
a collector in a separate private coordinator ledger. Do not mount that
ledger in the worker or in the JVM exercise. A byte stream on standard
input conveys no authority or independent proof of its provenance.

Use `chunks(rows, envelope=True, max_bytes=limit)` for the text pipeline.
This yields CSV columns `content,encoding`. Content is compact JSON with
the absolute integer index, original timestamp string and opaque text cells
such as `x0`. The encoding is `utf-8`. Empty strings preserve missing
cells. The raw `envelope=False` profile uses the common CSV projection
for transport comparisons. Compare digests only within the same encoding.
No interpolation, scaling, alignment or holdout selection occurs here.
The common byte limit is 8 MiB. Apply the smallest operator, worker,
broker and harness limit when constructing chunks. Both the split ledger
and receipt store must bind the channel order, mode and chunk limits.

Use `serve_http(chunk, port=port, token=token)` in a dedicated namespace
with the worker. Obtain `endpoint.profile(connection, selection)` only
for the read-only operator mount. The token must be a fresh, scoped,
32–128 character URL-safe opaque value. Omit it for an ephemeral random
credential. Never persist the profile in a benchmark report. The listener
accepts one exact GET path with a bearer and serializes responses. Keep
the peer in a bounded supervisor and use loopback only in the isolated
fixture or workload. Treat other processes sharing that namespace as
trusted. No peer can mint a Gateway lease.

Hold the immutable snapshot through probes, retries and restarts. On
ambiguous settlement replay the same bytes and verify the source
generation and receipt through the live controller. Advance only after
confirmation and suspension of the previous schedule. Identical bytes
may collapse and a newer broker value can obscure older ones. A read
alone never advances an experiment. A missing, oversized, malformed or
unconfirmed item blocks scoring. Reconcile under new authorization after
revocation or replacement.

## Reader fidelity

The test-only [facade](../../../services/intake/acquisition/testing/BUILD.bazel)
links the shipped [Worker](../../../services/intake/acquisition/worker/Worker.java)
and [Routes](../../../services/intake/acquisition/camel/Routes.java).
Each dispatch uses a new single-use job, compiled profile, Camel direct
route and Kamelet. A synthetic control validates the exact returned bytes
and SHA-256. The harness has no user-supplied endpoint or control-plane
address. It exercises the JVM classpath without Quarkus packaging.

| Driver | Disposable upstream | Constraints |
| --- | --- | --- |
| http | JDK HTTP server with a per-read bearer | Exact GET and identity bytes |
| aws2-s3 | Loopback path-style anonymous object GET | Tests the installed Web-backed reader. No S3 authentication, bucket policy, listing or notifications. |
| paho-mqtt5 | Minimal MQTT 5 retained QoS zero peer | One clean subscription and retained delivery. No broker durability or TLS. |
| opcua | Read-only JSON returned by a local HTTP collector fixture | No OPC UA server session, status attestation or commands |
| sql | PostgreSQL with pinned disposable TLS certificate and SCRAM | Single selection, read-only role and bound lookup |
| sftp | OpenSSH SFTP chroot with pinned ephemeral Ed25519 host key | One regular file |
| kafka | Redpanda and Apache Kafka producer in an isolated runner | One record on partition zero, latest committed snapshot, no consumer group |

The installed [industrial contract](../../../services/intake/acquisition/industrial/README.md)
permits exactly one signed 32-bit measurement. Use `opcua_snapshot(row)`
only for a single populated cell with a canonical integer text. Its channel
is the opaque alias and its sequence is the absolute row index. Recover
the original timestamp externally by that index. Decimal text, Boolean
text, missing values and multivariate records have no lossless mapping
under this contract. Count exclusions and report this as a separate
transport exercise. Never score a selectively thinned series.

## Execution

Run the following small targets with pinned BuildBuddy Bazel settings.
The manual servers target requires a fresh Docker-enabled Linux VM.
Each target supplies synthetic data. Use the same code paths with the
input commands below to qualify real observations.

```sh
bazel test --config=ci --config=ci-test --nocache_test_results --test_output=all \
  //benchmarks/science/transport:transport_test \
  //benchmarks/science/transport:camel_test
bazel test --config=ci --config=ci-test --nocache_test_results --test_output=all \
  //benchmarks/science/transport:servers_test
```

For an explicitly authorized projected-data run on the Docker test runner,
the coordinator can write exactly one approved chunk to the git-ignored
`benchmarks/science/transport/private/projected.csv` in a disposable
runner checkout. Verify the input digest against the private ledger.
Keep the worker, remote execution cache and build logs within the approved
data boundary. Bazel sends the file to the executor as a runfile. Never
include oracle files or pass the contents as a flag or environment value.
The following mode fails analysis if the input is missing. Remove the
disposable checkout after the run. Without this explicit setting the
target always uses the checked-in synthetic fixture.

```sh
bazel test --config=ci --config=ci-test --nocache_test_results --test_output=all \
  --define=science_transport_input=projected \
  //benchmarks/science/transport:servers_test
```

Run the following commands only in an isolated benchmark environment.
Supply one projected chunk per process. The servers launcher requires
Docker, OpenSSL and free loopback ports 15432, 10022 and 19092. It runs
the pinned service images from the existing storage and broker tests
using disposable credentials. Its input limit is 512 KiB. Replace
`x0` with the actual approved channel of the single collector snapshot.

```sh
bazel run --config=ci --config=ci-test --remote_download_outputs=all \
  //benchmarks/science/transport:replay < projected.csv
bazel run --config=ci --config=ci-test --remote_download_outputs=all \
  //benchmarks/science/transport:replay -- --opcua x0 < snapshot.json
bazel run --config=ci --config=ci-test --remote_download_outputs=all \
  //benchmarks/science/transport:servers < projected.csv
```

Require zero exit status and one matching digest per requested driver.
`read_ns` spans a single `Routes.acquire` call including slot installation
and client work. It excludes process startup, peer provisioning, the
synthetic poll and result comparison. These samples cannot establish
throughput, warm latency distributions, Gateway authorization, Bronze
admission, downstream visibility, live-provider compatibility or Native
execution. Keep digests in private evidence, outside metrics and traces.
