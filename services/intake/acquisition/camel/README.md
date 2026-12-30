# Leased Camel acquisition

One isolated worker deployment owns one tenant's profiles and credentials. Its supervisor owns a
single `Routes` instance and serializes work on a blocking worker thread. Camel provides routing
within that process. Workload identity, authorization, filesystem and egress isolation remain
external enforcement points.

## Runtime contract

1. Reconcile the Gateway's desired assignments. Call `remove` when an assignment disappears.
   A desired assignment without a token is inert. Dispatch only a fresh, currently valid lease.
2. On dispatch, `Routes` allocates one of 32 private integer slots. The only parameter of the
   `galadril-acquire` [route template](https://camel.apache.org/manual/route-template.html) is this
   slot. An unchanged revision reuses the consumer. A newer revision retires the prior consumer
   before installation. An older revision or a changed profile at the same revision fails closed.
3. The route calls a shared, code-defined
   [Kamelet](https://camel.apache.org/components/4.18.x/kamelet-component.html) through a fixed
   direct endpoint. The adapter uses the Camel Java DSL so that the installed template and its
   processor are defined together. Catalog entries supply discovery metadata only. Never accept
   route definitions, URI fragments, Kamelet locations or executable expressions from a job.
4. Only a one-use marker enters the exchange. The assignment, token, result and adapter failures
   stay on the calling thread. The Kamelet invokes the approved reader synchronously. An asynchronous
   hop or marker replay has no valid read capability. No Camel retries or upstream acknowledgments
   occur here.
5. The supervisor settles observations through Gateway. Empty reads and rejected observations have
   distinct outcomes. On uncertain teardown, discard the context. A fresh worker reconstructs its
   local slots from newly leased assignments. Gateway must fence stale leases across worker restarts
   and slot removal.

## Evidence

`//services/intake/acquisition/api:api_test` checks assignment bounds, redaction and snapshot
ownership. `//services/intake/acquisition/camel:routes_test` exercises the component on a JVM
`DefaultCamelContext`, including a full slot pool, route loss, component-route restart, revision
churn, cancellation and repeated teardown. Two contexts reuse a slot and source ID
with independent readers, profiles and route retirement. These tests use a synthetic reader. Quarkus augmentation,
native-image execution, live providers and replica failover require separate qualification.

## Extending acquisition without executable plugin routes

The [Maven lock](../../../../build/kotlin/maven_install.json) pins Camel
4.18.5 and Camel Quarkus 3.33.4. The [discovery catalog](../../../../platform/ingestion/catalog/README.md)
also projects source Kamelets 4.18.3. The projection lists many more
schemes than the [runtime](../../runtime/BUILD.bazel) ships. Review the
following decisions against each new lock and image. The recorded
[JVM and Native inventories](../../../../platform/ingestion/catalog/README.md)
resolved eight schemes each, including file and Kamelet, with zero
upstream source templates installed. This is historical image evidence.

| Upstream 4.18.x facility | Locked Camel module | Use at this boundary |
| --- | --- | --- |
| [File](https://camel.apache.org/components/4.18.x/file-component.html) | Yes, also a dependency of FTP | A directory consumer can poll files. Keep file ownership and path selection with the isolated adapter. No mounted plugin directories in Intake. |
| [HTTP](https://camel.apache.org/components/4.18.x/http-component.html) | No | An HTTP producer can issue GETs. The [worker](../worker/Worker.java) already uses [Web](../web/Web.java) with a fixed URI, no redirects and bounded responses. The catalog ID `https` identifies this transport. |
| [AWS2 S3](https://camel.apache.org/components/4.18.x/aws2-s3-component.html) | No | Object reads belong to a read-only adapter or the [storage reader](../storage/README.md). Never issue staging credentials. |
| [Jackson](https://camel.apache.org/components/4.18.x/dataformats/jackson-dataformat.html) | No | JSON marshalling is separate from the existing Jackson library for worker DTOs. Decode custom formats in the adapter. |
| [gRPC](https://camel.apache.org/components/4.18.x/grpc-component.html) | No | An RPC producer could call a service but provides no execution grant or isolation. Bind scientific execution downstream. |
| [Avro](https://camel.apache.org/components/4.18.x/dataformats/avro-dataformat.html) | No | Generic binary serialization cannot supply the authorized [Bronze](../../../../platform/ingestion/bronze/README.md) writer, lineage or delivery MAC. |
| [Kamelet](https://camel.apache.org/components/4.18.x/kamelet-component.html) | Yes | [Routes](Routes.java) uses one internal template and a synchronous one-use marker. A catalog reference never installs a template. |

### Deploy an immutable source

1. Declare the [SDK source](../../../../platform/plugin_sdk/README.md#acquisition-source-contributions)
   with component `https`. Independently verify the manifest, adapter bundle,
   dependencies, runtime image and tenant-specific grant as described in
   [acquisition](../../ACQUISITION.md#deployment-and-plugin-approvals).
2. In an isolated adapter, read a bounded file from a trusted read-only
   mount or run a reviewed reader. Validate it and any transformation
   **before** admitting requests. Preserve the input pin, revision, release
   time, acquisition time and transformation identity. Keep large files in
   governed storage and transfer bounded reference records. A digest alone
   cannot authorize a download.
3. For an exact snapshot, instantiate the [SDK WSGI application](../../../../platform/plugin_sdk/src/galadril_plugin_sdk/snapshot.py)
   as `SnapshotApp(payload, approved_sha256, credential)`. Obtain the
   expected digest independently. Generate a fresh random 32-byte secret
   encoded as unpadded base64url per grant. Expose one app per selection
   behind private HTTPS with rate, body and concurrency limits. Reject
   duplicate authorization headers, disable compression and redact headers.
   Configure the [worker profile](../worker/README.md) with driver
   `plugin`, path `/snapshot`, empty username, the same credential and
   the lower of the approved byte limit and 8 MiB. Keep credentials and
   endpoints outside plugin resources. Rotate the worker and adapter together.
4. Probe under a fresh lease, then activate through Gateway. The worker
   takes the exact response bytes. Destination filename and media type
   come from the approved publication. Match an existing Bronze parser
   or normalize to a supported representation before serving. A new
   binary format never implicitly registers a Bronze parser.
5. For a scientific service, declare an approved pipeline algorithm
   (see the [SDK example](../../../../platform/plugin_sdk/examples/science/plugin.json)).
   Materialize its step with
   `manifest.scientific_step("weather.forecast", step="project", input_from=("samples",))`.
   Require the current publication, transfer and artifact pins at execution.
   A step declaration neither starts a service nor attests its isolation.
   Keep external interpreters and format-specific transformations in
   separately qualified plugin workloads. A probe cannot trigger them.

The SDK acquisition test checks exact bytes and refusal cases. Test the
deployed adapter with its own image, network policy and live grants.
Require a denied capture on stale generation, revocation or lease expiry,
and verify downstream admission independently before declaring delivery.
