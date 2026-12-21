# Governed acquisition

Use the Intake image with `--acquire` for one isolated tenant worker. The
ordinary command continues to consume authorized object notifications.
It remains the only Bronze engine in a deployment. Never give the
acquisition process the Bronze signing key, an ingestion permit key,
an S3 staging writer or a Kafka publication identity.

## From publication to observation

1. Publish a GOL ingestion contract through Registry. Pin a primary source,
   ontology symbol, pipeline revision, permitted group, filename and media
   type. The operator assigns the worker a read-only account, a bounded
   selection and an allowlisted network destination. See the [isolated
   deployment example](../../infrastructure/kubernetes/acquisition/README.md)
   for both mounts, network rules and rotation order.
2. Open Studio **Settings → Sources**. Choose a reader, an approved
   connection, selection, schedule and authorized destination. The
   administrator can narrow the period of retention and slow down reads.
   Purpose and classification are fixed by the grant. Retention here is
   a declaration in Registry. Configure actual expiry in the storage and
   downstream governance policies before accepting regulated data.
3. Save a draft and validate the exact publication. Test requests a
   one-shot read under a separate probe lease. Its bytes never reach
   Gateway. Activate the validated source to allow captures. Suspend
   before replacing a spec. An edit changes ownership to the editor and
   requires new validation. Revoke before deletion. Deleted IDs remain
   reserved. A conflicting tenant revision requires a reload.
4. The worker polls the private Gateway. The server derives the tenant
   from the authenticated worker. The response carries opaque aliases,
   a generation and at most one leased job. Camel installs code-owned
   [templates and a Kamelet](acquisition/camel/README.md) on demand.
   A failed poll retires local routes. The next valid snapshot reconciles
   them. A lost replica's lease expires after 60 seconds on the database
   clock. The worker consumes its one-use permission within 45 seconds
   of starting the poll. Gateway rechecks the lease at settlement.
   Operators must provision synchronized clocks for signed requests.
   PostgreSQL reserves request nonces across replicas and enforces the
   minimum interval across probes and captures of a shared selection.
5. The lease binds completion to the generation, worker and replica.
   Gateway verifies the content digest, size, live owner, group, policy
   and current GOL destination before the [upload service](../gateway/src/application/usecases/uploads.rs)
   stages and inspects the data. A successful worker submission confirms
   this handoff. Downstream processing has separate acknowledgments.
   Existing object evidence, read and publish permits, GOL preparation
   and authenticated Avro delivery with binary CloudEvents remain in force.
   Vision independently checks the delivery and current authority.

Use immutable profiles. A source ID has at most one live generation.
The idempotency scope includes tenant, source, generation and item identity.
Snapshot readers hash exact bytes, so an unchanged snapshot can coalesce.
An interrupted response can leave the result unknown. Let the lease expire
and acquire a fresh one. Never retry a token. Schedule separate selections
for independently retained objects. Do not rely on snapshot polling for a
lossless event log or acknowledge durable upstream offsets on this path.

## Reader boundaries

The [versioned projection](../../platform/ingestion/catalog/README.md)
contains 393 Camel schemes and 94 source Kamelets. The
[deployment policy](../gateway/src/domain/source_policy.rs) admits only
the explicitly implemented reader IDs. An installed reader has code in
the distribution. A tenant can use it only through a matching grant.
An isolated fixture establishes the tested operation and runtime only.
Do not infer production qualification from an installed component or a
successful probe.

There are 38 built-in reader IDs. All are available to JVM deployments.
The [packaged worker tests](runtime/acquisition/README.md) establish
`qualified` for exactly six built-in operations on synthetic snapshots
in both images, using `http`, `opcua`, `camera`, `geojson`, `rte` and
`press`. The generic `plugin` reader runs in both images but a deployed
plugin remains unqualified. A Native worker rejects the entire mount at
startup if any other driver is present. Use a JVM worker for those
profiles. The catalog describes compatibilities independently of the
operator's actual image, network, endpoint and grant.

| Family | Available read operations | Operational limits |
| --- | --- | --- |
| [Web](acquisition/web/README.md) | HTTP, REST, OpenAPI and WebSocket | Fixed GET operations and a single WebSocket message. No specification resolution or subscriptions. |
| [Brokers](acquisition/broker/README.md) | Kafka partition snapshot, MQTT 5 retained message and mail relay | Dedicated bounded brokers. No consumer group, mailbox mutations or upstream commits. |
| [Storage](acquisition/storage/README.md) | Public S3 GET, PostgreSQL view, pinned SFTP file | Read-only grants. JDBC and SFTP require JVM qualification with the selected provider. |
| [Industry](acquisition/industrial/README.md) | Passive loopback TCP and UDP, OPC UA, PLC4X, Modbus and CoAP snapshots | The last four require a trusted collector. No direct device client or write commands. |
| [Edge](acquisition/edge/README.md) | Camera index, MediaMTX path and RTSP metadata, Ringil projection | No camera control, RTSP negotiation or raw video ingestion. Keep large artifacts in object storage. |
| [Earth](acquisition/earth/README.md) | Copernicus, STAC, FIRMS, EUMETSAT and GeoJSON | Constrained snapshots. No asset dereferencing or bulk imagery downloads. |
| [Transport](acquisition/transport/README.md) | GTFS, GTFS-RT, SIRI, DATEX II, RTE and AIS | Selected feed profiles only. Validate rights and the exact schedule or real-time representation. |
| [Finance and information](acquisition/finance/README.md) | Open Banking, Powens, FIXML, RSS, Atom, press and institutional data | Read-only pages or feeds. No consent initiation, payment, FIX session or order placement. |

Match the exact downstream GOL input format. The format checks in readers
do not establish that a given feed can be consumed by an existing Vision
pipeline. Use bounded reference records for media, archives or documents
that exceed quotas. Fetching referenced URLs is outside the worker.
Operators own upstream consent, licensing, data minimization, account
revocation, TLS trust and object lifecycle enforcement.

## Deployment and plugin approvals

Without `GALADRIL_ACQUISITION_POLICY_FILE`, Gateway loads discovery metadata
with no worker keys or grants. Only `/run/acquisition/policy.json` is accepted.
Keys under `/run/acquisition/keys` are unique 32-byte values indexed by
worker slug. The worker sees only its local `profile.json` and `worker-key`
in one private read-only mount under `/run/acquisition`. Grant at most 32
connections and 32 live sources per tenant, 32 selections per worker,
8 MiB per observation and a lower bound on the interval. Use separate
workloads for different tenants, groups, classification tiers and each
restricted connection. Enforce egress against actual peer addresses,
including broker discovery and DNS changes. Network policy and process
isolation are required even when headers are signed.

A [plugin source](../../platform/plugin_sdk/README.md) declares inert
metadata. An operator must review and deploy its adapter independently,
pin its artifact digest and review the exact manifest bytes. Add an
entry to the policy's `plugins` array with the JSON string `manifest`,
its lowercase `manifest_sha256`, the selected `source`, the approved
`adapter` and its lowercase `digest`. Use the source ID as the connection's
connector and the worker's fixed `plugin` driver. The adapter exposes a
read-only HTTPS snapshot on the isolated network. The optional Kamelet
reference selects catalog metadata. Run the reviewed Kamelet at the
adapter boundary. Gateway never interprets plugin code, templates or
expressions. It cannot attest to the bytes of a remotely running
adapter. Operators must pin those independently and rotate grants on
change.

## Diagnostics

Use the [Intake dashboard](../../docs/src/operations/intake_dashboard.md)
and existing OTLP route. No worker metrics listener is required. Treat
source status, current authorization and downstream settlement as
independent signals. A low rate can reflect pacing, no data, a stale
lease or an upstream failure. Check the current generation, status, quota
and dedicated workload before changing a grant. Do not copy payloads,
connection details, proof headers, lease tokens or keys into diagnostics.

See the [qualification record](../../build/quality/CONFORMANCE.md#governed-source-acquisition)
for the measured workloads, negative controls and outstanding integration limits.
