# Transfer of Bronze ownership

The repository has one implementation. The previous Rust executable and
the three historical contract audits are recoverable from Git revision
`551822412` under `services/intake`. The [shared library](../../platform/ingestion/bronze/README.md)
and [process binding](bindings/README.md) remain part of the production
path. Neither is an independent consumer.

**The architectural migration is complete. Production remains on hold.**
Repository integration does not authorize a production switch.
The [historical CSV decision](../../build/quality/CONFORMANCE.md#csv-authority-and-evidence)
cannot be attributed from the retained evidence. Its attribution is closed
and is not a release prerequisite.

## Evidence required before a production switch

Qualify the current image, readers and deployment configuration in an
isolated installation before starting the production drain. Record the
image digests, pinned publications, applicable grants and test results.
Keep the hold in place while any required path lacks evidence or has an
unexplained admission, isolation or delivery failure.

| Current path | Evidence to retain |
| --- | --- |
| Authorized upload and acquisition | For each enabled reader and tenant boundary, verify the approved source, credentials, lease and generation through inspection, immutable promotion and the Gateway journal. Identify simulated and live providers separately. |
| CSV and protected Vision effects | Verify rejection of an invalid batch and successful processing of a subsequent valid batch. Reconcile per-row outcomes, identity writes under the execution fence, expected sink effects and drained authorization outboxes with live Gateway and Registry decisions. |
| Refusal and recovery | Verify that revoked, expired and cross-tenant inputs cannot produce unauthorized effects. Check that outages leave uncertain work replayable, replay obtains fresh authority and a completed prefix causes no duplicate durable effects. |
| Target runtime | Verify broker ACLs, offsets, mounts, network isolation and reader compatibility for each selected image. Check throughput, resource use, saturation and recovery under the intended load. Confirm OTLP recovery and positive admission and transfer panels in Grafana. |

Use the [measured limits](../../build/quality/CONFORMANCE.md#measured-delivery-and-observability)
when assessing evidence. A valid signed frame decoded by Vision establishes
ingress only. For a new refusal, preserve bounded, correlated diagnostics
from the current run. Never infer a grant from another row's success.

## Prepare and drain

1. Inventory all producers, topic partitions, group members and offsets
   on the target cluster. Pin the running and proposed image digests,
   Registry publications and source revisions, schema IDs and GOL bindings.
   Confirm that all active upload sources have a writer path. Publish a
   reviewed successor for any invalid declaration. Never edit a revision.
2. Pause uploads and source acquisition. Disable new assignments. Let active
   leases finish or expire and reconcile their generation, quota, staging
   objects and receipts. Resolve partial promotions with the existing
   uploader and journal. A missing acknowledgment requires investigation.
3. Keep the existing consumers and authorities running until every admitted
   object has a terminal result. Reconcile outstanding publish permits,
   rejected siblings and uncertain deliveries. Record input and output
   end offsets again after the relay and any redeliveries quiesce.
4. Drain **both** the notification group and the Vision groups for every
   raw partition through the recorded ends. Verify durable Vision effects,
   execution fences, pending authorization edges and outboxes. Check for
   stale headers and delayed relays. Earlier records without the binary
   CloudEvents profile will be rejected by the new receiver.
5. Stop the previous owner. Verify zero active members before replacement.
   Persist each next offset together with partition identity, earliest
   available offset and log end. Block on missing or out-of-range offsets,
   a changed partition map, competing ownership or unconfirmed effects.
   The new consumer uses earliest for a fresh group. A lost offset can
   replay retained data. Never use group resets as a migration step.

## Activate and recover

Deploy compatible Gateway v2, Registry and Vision together while intake is
stopped. Follow the [deployment checklist](../../infrastructure/docker/INTAKE.md).
Preserve the broker, `galadril-pipeline` group, `s3-notification`, service
identities, admission keys, object versions, schemas, journal and effect
ledger. Only isolated fixtures use `galadril-e2e`. Start one owner using
the JVM image unless a qualified amd64 workload calls for Native. There is
no mixed-version rolling interval. Check assignment, next offsets, secrets,
profile mounts, permitted destinations and Collector receipts.

Admit a controlled canary, verify the journal transition, raw signature,
live GOL admission and resulting Vision effect, and reconcile offsets before
reopening sources. On any discrepancy pause producers again, fence the
consumer and retain all evidence. Recover with one compatible image after
reconciling the journal and live authorities. A historical engine alone
cannot roll back the new wire contracts. Never restore an older journal
over newer broker effects, reuse expired leases, rotate keys mid-drain,
downgrade admission or run two publishers.
