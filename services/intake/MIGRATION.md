# Transfer of Bronze ownership

The repository has one implementation. The previous Rust executable and
the three historical contract audits are recoverable from Git revision
`551822412` under `services/intake`. The [shared library](../../platform/ingestion/bronze/README.md)
and [process binding](bindings/README.md) remain part of the production
path. Neither is an independent consumer.

**Hold production rollout.** Resolve the [CSV discrepancy](../../build/quality/CONFORMANCE.md#bronze-cutover-review)
and qualify the target installation before authorizing a switch. Comparing
signed input and Vision decoding cannot establish execution of a protected
downstream effect. No production state was moved by the repository change.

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
