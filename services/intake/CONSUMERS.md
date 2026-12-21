# Consumers and durable boundaries

| Owner | Obligations before progress |
| --- | --- |
| [Acquisition worker](ACQUISITION.md) | Reconcile tenant-scoped source assignments and renew authority for each bounded read. Submit captures to Gateway only. A probe produces no upload. |
| [Gateway](../gateway/src/application/usecases/uploads.rs) | Authenticate principal and delegation, recheck source generation, reserve quota, quarantine and promote the inspected version. Persist the original issuer, group, resource and immutable publication. Distinguish replay, confirmed revocation, contention and authority loss. |
| [Storage relay](../../infrastructure/docker/s3-notifications.yaml) | Forward storage events to the private input topic. An event is an untrusted hint and can repeat or contain multiple objects. |
| [Registry](../../platform/registry/src/domain/ingestion/publication.rs) | Bind the upload route to the exact tenant, block, revision, source, topic and nonblank writer reference. A draft permits incomplete input. Review and release an immutable successor to change the route. |
| [Intake](README.md) | Inspect and validate the promoted version, resolve live grants and prepare the entire object. Reauthorize sends. Wait for broker and journal settlement across all siblings before the synchronous commit. |
| [Vision ingress](../../platform/vision/rust/CLOUDEVENTS.md) | Authenticate the exact binary frame and key, validate the writer against the publication, require the current Gateway decision and sign the precise downstream input. Hold pending deliveries for retry. |
| [Vision execution](../../platform/vision/src/galadril_vision/application/execution.py) | Bind the admitted command to its immutable block and its source. Require explicit GOL effects for protected data, prototype reads, transfers and fenced writes. Preserve typed denials, outages and correlation without exposing the data. |

A broker acknowledgment does not establish a Gateway receipt. Neither
establishes a committed Vision effect. Duplicate prefixes can reach the
broker between a send and journal completion. Preserve stable observation
keys and the destination's execution ledger across restarts. A previously
signed message never overrides revocation. Keep replay, settlement and the
[wire rules](WIRE.md) under separate tests.

See the [drain procedure](MIGRATION.md), [packaged tests](runtime/observability/README.md)
and [full integration scenarios](../../tests/e2e/README.md#camel-bronze-qualification)
for evidence boundaries.
