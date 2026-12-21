# Read-only broker snapshots

The worker calls `Broker.read` inside the leased acquisition route. Each call opens a
fresh client for one operator profile. A probe follows the same network path as a
capture and discards the result. The driver has no Gateway credential, uploader,
Bronze delivery key or output producer. The caller must enforce lease validity
and publish only through the existing upload and admission path.

The snapshot identity is SHA-256 over the exact payload. Equal content on the
same source generation can collapse across polls. This contract fits current
state and retained samples. It cannot provide lossless stream consumption, retain
all equal-valued events or establish exactly-once delivery.

| Driver | Operator path and transport | Snapshot contract |
| --- | --- | --- |
| `kafka` | `/topic/partition`, canonical nonnegative decimal partition. TLS with hostname validation. No username or password. | Assign exactly one partition, read committed records in the final 16 offsets preceding the sampled last stable offset, and return the most recent visible value. Empty window, latest tombstone or empty value means absent. Offset truncation, broker failures and timeouts require retry. An oversized value in the window rejects the read. No group, commits, implicit topic creation, metrics push or live subscription. |
| `paho-mqtt5` | `/station/latest` reads literal topic `station/latest`. TLS with hostname validation. Optional operator username and password together. | One MQTT 5 retained publication at QoS zero. Fresh client ID, in-memory state, clean start, zero session expiry and no reconnect. No wildcards or retained publish. Live messages do not substitute for retained data. Only a successful subscription still connected at the end of the observation window can report no retained value. An observed disconnect before that deadline requires retry. |
| `mail` | Fixed HTTPS URL of an approved read-only relay. Optional bearer credential and no username. | One Internet message with ASCII header lines of at most 998 bytes and a CRLF separator in the first 64 KiB. Preserve MIME bytes exactly. Do not fetch references, expand attachments or infer sender authority. This validates framing only. No IMAP, POP, SMTP, mailbox discovery or flag changes. |

The only cleartext exception is the exact IPv4 loopback address in an isolated
test or operator sidecar namespace. MQTT disallows credentials there. For each
source, pin egress to the reviewed broker set, including **advertised Kafka
addresses**, independently of bootstrap DNS. Limit access at the broker to one
read-only topic and enforce tenant separation. Reject configuration that enables
ambient proxying, client debug logs or unapproved trust stores. Suppress library
logs that may include topic names, addresses or upstream diagnostics.

Use a dedicated workload with hard memory, CPU and network limits. The deadline
is shared between protocol operations. DNS resolution and client teardown can
outlast it. Do not reuse the workload slot until termination has completed.
The assignment bounds what the adapter hands to Gateway. Broker and relay
quotas must bound inbound records, compressed batches and packet sizes **before**
delivery. Kafka can exceed a fetch cap for the first batch. Eclipse Paho 1.2.5
allocates the receive packet before applying its maximum size check. The client
limits are insufficient against a hostile broker.

## Evidence boundaries

Run `bazel test --config=ci --config=ci-test --nocache_test_results //services/intake-kotlin/acquisition/broker:all`
on BuildBuddy. The focused JVM targets cover invalid assignments, a digest-pinned
Redpanda instance in a disposable Docker VM, an MQTT wire simulator and a loopback
HTTP mail relay. The MQTT peer exercises a quiet subscription and an immediate
disconnect after SUBACK. The Kafka reader uses the pinned JDK and its own deploy
jar under a non-root, read-only container profile. The test requires Snappy to load
from its private executable tmpfs while general temporary storage remains noexec.
These cases do not prove Quarkus worker image reachability, operator TLS,
mailbox access, downstream admission or deployment isolation. Verify those in
their owning profiles before enabling a connector. Lossless streaming would
require another contract with fenced durable cursors coordinated with confirmed
Gateway capture.

See the [Kafka consumer settings](https://kafka.apache.org/41/configuration/consumer-configs/),
[Eclipse Paho client sources](https://repo.maven.apache.org/maven2/org/eclipse/paho/org.eclipse.paho.mqttv5.client/1.2.5/),
[MQTT 5.0 specification](https://docs.oasis-open.org/mqtt/mqtt/v5.0/os/mqtt-v5.0-os.html)
and [Internet message format](https://www.rfc-editor.org/rfc/rfc5322).
