# Intake service

Intake consumes S3 notifications and emits admitted observations. Gateway
owns the upload journal and Registry owns the published source contract.
See [File admission and recovery](secure_uploads.md) for deployment settings
and [Published ingestion contracts](ingestion_contracts.md) for authoring.

## Workload boundary

Kotlin starts Camel Kafka inside Quarkus with no public listener. A
single poll thread owns the input, publication and synchronous offset
commit. Its private Rust child holds storage evidence and signing keys and
uses the shared Bronze library. Both processes run under one
workload identity. Gateway and Loth retain authority over every transfer.
The JVM image is the default. Native is an alternative for explicitly
qualified readers on Linux amd64. One group owns the notification stream.
The JVM and Native entrypoints use the same application and delivery contract.

The repository migration is complete. Production rollout remains on hold
until the selected readers and deployment pass current admission, recovery
and durable Vision effect checks. The historical Rust CSV refusal cannot
be attributed from the retained evidence. It sets no policy precedent.

Provision the input topic before starting the service. Limit the workload
to consuming that topic with the provisioned group and producing to the
approved source topics. Deny administration and command-topic access.
The local test broker does not demonstrate production network or ACL policy.
See `services/intake/README.md` for operating limits and
`services/intake/MIGRATION.md` for the required drain procedure.

The optional acquisition worker uses the same image with `--acquire` and
separate mounts per tenant and credential domain. It checks out a one-use
lease and returns a bounded capture to Gateway. A connector entry, a poll
response and a successful probe each convey different information. None
authorizes direct publication. Gateway independently verifies the current
generation, owner grant and destination before accepting a capture.
Consult `platform/ingestion/catalog/README.md` for the reader matrix.

## Event processing

1. Read the actual object metadata. Validate the tenant partition, delegation,
   issuer, authenticated storage marker, size and digest. A missing object
   requires consistent absence in the configured bucket before Intake can
   retire a late notification.
2. Obtain a read permit from Gateway for this attempt. A raw key match alone
   cannot select a pipeline. Use the authorized tenant, pipeline, immutable
   revision and source. A secondary attachment never triggers a separate run.
3. Load the published deployment, read the object conditionally and check its
   digest. Validate the whole batch against the parser and pinned writer
   schema before sending any observations. A deterministic failure closes the
   attempt through the rejected phase.
4. Renew the grant during delivery. Send each observation with tenant, pipeline
   and revision headers. The MAC covers those fields, topic, key and exact
   value. Vision checks the binary CloudEvents profile separately and
   reopens the GOL authority for the first block. Authentication
   and authorization are repeated before execution and delivery.
5. Acknowledge the delivery in Gateway after the broker confirms publication.
   An interruption can replay a prefix of the batch. Maintain stable identifiers
   and consume idempotently. Keep the notification offset uncommitted on
   dependency failure.

Intake does not write PostgreSQL transaction state directly. Gateway uses
tenant-scoped transactions and a generation check to arbitrate competing
deliveries. A storage event can arrive before promotion commits. The permit
endpoint returns a retry during that window and a terminal refusal when the
object is ineligible.
