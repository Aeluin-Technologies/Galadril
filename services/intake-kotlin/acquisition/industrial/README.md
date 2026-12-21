# Industrial acquisition

The worker receives one observation per lease. A job must select the industrial family, its
driver must match the operator profile and the lease token must be present. The Gateway owns
authorization and renewal. The worker never writes a device command. Content identity uses
the exact payload bytes. Identical repeat readings collapse unless the producer includes a
distinct sequence or event time. The GOL source must accept the observed representation.

## Receive-only sidecars

Both profiles require literal 127.0.0.1, an unprivileged peer port and empty credentials.
Dedicate the workload network namespace and sidecar to one trust domain. Loopback and port
filtering provide no peer authentication. A co-resident process could impersonate the sender.
The operator binds exactly one channel to each profile. The driver cannot demultiplex frames.

| Driver | Operator path | Framing |
| --- | --- | --- |
| tcp | `/receive` | Connect without a proxy and receive one nonempty record delimited by EOF. The socket sends no application data. |
| udp | `/receive/41001` | Bind the selected local port (1024–65535, distinct from peer), accept one nonempty datagram from the configured peer. |

TCP has a connection and receive deadline. UDP listens only during the leased read and can
lose, duplicate or reorder observations. There is no retransmission, acknowledgement or durable
buffer. A byte beyond the lease quota causes rejection rather than truncated delivery. See
[JDK Socket](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/net/Socket.html)
and [JDK DatagramSocket](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/net/DatagramSocket.html).

## Collector snapshots

These four driver names select HTTP snapshot validation. An independently provisioned collector
must perform the upstream read and attest its quality by returning the agreed representation.
The worker uses the shared Web adapter, with HTTPS outside the loopback simulator and an optional
read-only bearer credential. A response must contain exactly one UTF-8 JSON object, at most
1024 bytes and within the job quota. The channel equals the approved selection. Sequence is a
nonnegative signed 64-bit integer and value is a signed 32-bit integer, further restricted below.

```json
{"driver":"modbus","operation":"read-input-register","channel":"temperature","sequence":44,"value":25}
```

| Driver | Required operation | Collector responsibility |
| --- | --- | --- |
| modbus | read-input-register | Return one unsigned 16-bit input register from [function 04](https://www.modbus.org/file/secure/modbusprotocolspecification.pdf). |
| opcua | read-value-good | Check the value status on [Read](https://reference.opcfoundation.org/specs/OPC-10000-4/5.11.2). |
| plc4x | read-ok | Verify the selected tag has an OK [PLC4J read response](https://plc4x.apache.org/plc4x/pre-release/users/getting-started/plc4j.html). |
| coap | get-content | Export one successful [GET with 2.05 Content](https://www.rfc-editor.org/rfc/rfc7252.html#section-5.8.1). |

This envelope is local to the collector integration. The adapter has no upstream session,
subscription, device driver, certificate enrollment or independent proof of device origin,
operation, freshness or sequence progression. Verify upstream rights and vendor licensing before
provisioning any collector. No hardware, live feed, native image or production delivery is qualified.

## Evidence scope

The Bazel target pattern `//services/intake-kotlin/acquisition/industrial:all` includes JVM tests.
`passive_test` uses isolated TCP and UDP peers with seed 7331, competing datagrams, idle sockets
and frame-size boundaries. `snapshot_test` mutates operation, channel, value, sequence, structure
and duplicate fields. `industrial_test` runs a loopback HTTP simulator for each collector schema,
checks byte identity and rejects mismatched assignments and prohibited profiles. These simulations
do not establish device protocol interoperability or load capacity.
