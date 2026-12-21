# File admission and recovery

Studio, approved extensions and SDK clients select a logical destination from
[the published contract](ingestion_contracts.md). Gateway owns the admission
decision. The object store accepts only a short-lived conditional PUT to an
isolated staging key. A successful PUT means the transfer completed. A
storage notification, a known object key or a schema grant alone cannot
authorize a read, ingestion or inference.

## Deployment

1. Apply the Gateway migrations including `202612200001_ingestion_uploads.sql`.
   Use the application role with forced tenant row-level security. Provision
   a dedicated staging bucket with no public reads, no user listing and no
   ingestion notification. Grant Gateway the permissions to inspect versions,
   issue conditional PUTs, promote objects and clean up expired versions.
   Use strong read-after-write and list consistency. Permit only Gateway to
   write promoted objects. Enable versioning where supported.
2. Install the pinned Gateway image and provision its dedicated
   [private verdict slot](isolated_execution.md). The slot contains
   `/upload-inspector`. Give Gateway the separate execution credentials
   and approved digest. Deploy the local ClamAV workload in the same trust
   boundary. Share only the scanner socket directory with Gateway. Keep
   scanner scratch ephemeral and prevent outbound document transmission.
   Before opening traffic, verify a clean upload and the refusal of an
   upload with each mandatory service stopped independently.
3. Generate three distinct 32-byte binary secrets in the operator's secret
   manager. The Kubernetes deployment uses the Secret names and keys below.
   In Compose, point the corresponding variables at read-only **files**.
   Never store the secret values in Compose, a pipeline definition or a
   browser session. Keep the existing GOL effect and worker keys separate.

   | Workloads | Kubernetes Secret | Key | Compose path variable |
   | --- | --- | --- | --- |
   | Gateway and Intake | `ingestion-secrets` | `intake-key` | `GALADRIL_INGESTION_SECRETS_PATH` |
   | Intake and Vision ingress | `ingestion-delivery` | `kafka-key` | `GALADRIL_INGESTION_DELIVERY_PATH` |
   | Gateway and Vision ingress | `gol-handoff-secrets` | `issuer-key` | `GALADRIL_GOL_HANDOFF_KEY_PATH` |

4. Restrict `POST /internal/ingestion/permit` on port 8081 to Intake. Protect
   this internal channel with workload identity and mesh transport security
   across pods. Compose uses loopback inside the shared proxy network namespace.
   The permit request requires one `x-galadril-ingestion-contract: 2` header.
   Every grant must carry the immutable binding. Configure Vision ingress with
   `attest_native_inputs`. Of the Vision processes, only ingress receives
   the handoff issuer key. Drain pending notifications and raw records before
   rotating keys or enforcing the binary CloudEvents profile on a live group.
   Rotate both endpoints together, restart them, then resume admissions.
5. Serve the staging path through the same HTTPS origin as Studio. Strip
   cookies and authentication headers at the object-store route and exclude
   query strings from logging. If storage uses a separate host, set
   `NUXT_PUBLIC_UPLOAD_STORAGE_ORIGIN` to that exact HTTPS origin, restrict
   CSP and CORS to the deployment, and disable redirects there. The extension
   transport uses its configured internal storage origin. Both transports
   validate staging coordinates and signed headers.
6. Publish and authorize the relevant ontology and deployment in each tenant.
   For document access, install the exact approved operator bundle described
   in [Published ingestion contracts](ingestion_contracts.md). Check that
   querying `uploadDestinations` as the intended actor returns the expected
   scopes and format limits. Never synthesize a default when discovery fails.
   Re-admit older unpinned objects under the approved contract before use.

### Authorizing document scopes

Use the ordinary tenant membership and ontology permissions. Authorize the
GOL schema and destination separately. The following example describes a
Library writer in tenant `research`. Apply the grants via the deployment's
authorized identity provisioning process.

- Use the ontology object `research/galadril.ingestion`. Encode each SpiceDB
  object ID exactly once using the production bridge. A literal dot becomes
  `=2E`. Grant the appropriate view and edit permissions.
- For each GOL resource, encode the UTF-8 bytes of the tenant, module,
  entity name and instance independently as lowercase hex. Join the four
  encoded components with hyphens, as in `Instance::object_id`.
- Bind the schema instance `__schema` of `LibraryDocument` to the tenant and
  ontology. Grant `metadata_readers` to the actor. Bind the data instance
  `ingestion:library` to the same tenant and ontology and to a protected source
  such as `research/ingestion/library`. The source must have a tenant parent
  and an effective view grant. Grant `writers` for upload and `readers` for
  read-only access. Revoke both to withdraw access.
- Repeat with `ProjectDocument` and `ingestion:project` or `TemporaryDocument`
  and `ingestion:temporary` as needed. Project membership, file ownership,
  temporary session and privacy rules apply in addition to the GOL check.
  See `provision_document_contract` in `tests/e2e/gateway_scenario.py` for
  executable test provisioning. Its fixture administrator is unnecessary for
  ordinary document use.

## Client protocol

Discover destinations before selecting files. An explicit pipeline selection
includes all three identifiers. Server-side resolution of an omitted selection
requires exactly one matching, authorized publication. A changed revision
requires a new decision. An extension must also match its approved source
capability and release.

```graphql
query Destinations($group: String) {
  uploadDestinations(groupId: $group) {
    destination scope groupId pipelineId revisionId sourceId
    formats { mediaType extensions }
    maxBytes metadata effects
  }
}
```

Generate a UUID per operation. Compute SHA-256 over the full original and
encode it as standard base64. Reserve via `requestStagingUpload` or
`beginPengoloUpload`. Use the name, size, media type, checksum, published
selection and declared metadata consistently on every retry. Never log the
ticket. Send the exact bytes with the returned headers, including
`If-None-Match: *`. Do not send dashboard cookies to storage.

Call `completeUpload` or `finishPengoloUpload` to start verification.
A 412 response after a lost PUT acknowledgement is safe to reconcile only by
asking Gateway to verify the existing object. A retry of an interrupted PUT
starts from byte zero. A completed admission can be replayed idempotently.
Studio retains the queue across navigation within the same tab, clears it on
identity changes and does not persist file handles or URLs across reloads.

| Observable state | What it establishes |
| --- | --- |
| Reserved | Identity and quota are bound. No content is available. |
| Transferred | Storage received the PUT. Processing remains prohibited. |
| Verifying | The decision is pending, including any interrupted copy. |
| Admitted | Required checks and release have succeeded. Processing may still be pending. |
| Indexed | Library returned a completed index projection for the file. |
| Processed | The workflow returned the matching execution result. |
| Rejected or cancelled | A new action may be required. A rejected record batch cannot start a pipeline. |

Query `uploadStatus(stagingKey: ...)` to reconcile an interrupted pipeline
transfer. Use `cancelUpload` before the promotion claim. For Library, use
the file receipt and `deletePengoloFile` to abandon the reservation. Pending
reservations never appear in the shared project listing or become pagination
cursors. Byte percentages are reported only when the transport observes
bytes. Same-origin cookie-free transfers use an indeterminate indicator.

## Isolation and content controls

The controls follow the [OWASP file upload guidance](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html).
They combine a server-selected path, suffix and media allowlists, signed
length and digest, streaming identity verification and bounded parsing.
Two concurrent inspections are permitted per Gateway process. The
[private execution deployment](isolated_execution.md) can tighten this limit.
Gateway binds the authenticated tenant, actor, object, MIME and exact bytes
to a single `verdict.v1` operation. It requires a verified empty response
before proceeding to ClamAV. An unavailable remote controller blocks the
upload. Only the dedicated slot starts the inspector. Each Linux
worker handles one file, with an empty environment, no filesystem or network
syscalls after initialization, no output, 384 MiB of address space and six
CPU seconds. Gateway limits parser wall time to ten seconds and the local
[ClamAV INSTREAM exchange](https://docs.clamav.net/manual/Usage/ClamdProtocol.html)
to twenty seconds. Failure, timeout, malformed reply or an unavailable
mandatory control blocks admission.

The policy rejects unsafe content. It never silently rewrites evidence.
PDFs must parse in strict mode with bounded structure and page count. Scripts,
launch actions, embedded files, interactive forms and encrypted files are
rejected. Raster images must decode within pixel and allocation limits. Text
acceptance requires UTF-8 and screens for binary signatures and active markup.
Structured parsers enforce record limits and reject spreadsheet formula
payloads in delimited input. ZIP inspection rejects nested archives, links,
overlapping entries, traversal and excessive expansion. At most 128 entries,
25 MiB per file, 64 MiB total and 100-fold expansion are allowed in the
document profile. Administrative plugin imports have a separate, stricter
declarative profile and still require Registry review. No archive member is
extracted onto the host.

Keep originals immutable. Generated documents receive a distinct receipt
and checksum. Retain the source references and transformation provenance
alongside derived outputs. Redacted and private projections do not replace
their sources. Rejection and isolated parsing are the neutralization strategy
for unsupported active content. No general-purpose PDF rewriting service is
assumed. Neither static inspection nor antivirus guarantees that an accepted
file is harmless. Continue treating extracted text as untrusted evidence.

The pinned scanner uses bundled definitions and no cloud submission.
Operators must periodically rebuild or replace the pinned scanner image with
a reviewed [ClamAV release and updated databases](https://docs.clamav.net/manual/Installing/Docker.html).
Check database freshness before rollout and at runtime. Disable admissions
if the freshness policy is exceeded. Socket readiness alone cannot establish
the age of definitions.

## Recovery, revocation and diagnostics

Gateway charges a shared one-hour quota across document and pipeline
reservations under a tenant-scoped transaction lock. Each actor may have
64 pending uploads and reserve up to 256 files or 1 GiB per hour. The
corresponding tenant limits are 2,048 files and 4 GiB. Published limits can
be stricter. Cancellation does not immediately release a quota charge while
a signed PUT could still be used.

A versioned journal arbitrates verification, promotion, cancellation and
delivery. PostgreSQL, SpiceDB, object storage and Kafka do not share a
transaction. Conditional writes, repeated authorization, terminal audit and
a committed release fence keep partial copies unavailable. Reconciliation
claims expired promotions and verifies the exact storage identity before
removing orphaned effects. A separate bounded sweep revisits staging objects
and delete markers older than 90 minutes, including late PUTs after
cancellation. Grant the maintenance workload access to the staging version
inventory. Monitor deferred cleanup and retained capacity.

For raw transfers the audit resource ID is the lowercase hexadecimal
SHA-256 of the UTF-8 staging key. This reference joins the reservation,
retry, cancellation, completion and invalid-record decisions for one
ticket, even when two files have the same name. Look it up only within
the authorized tenant. Document events use the document ID. Neither
reference authorizes an operation.

Intake validates the entire encoded batch before sending its first record.
After a broker interruption, a prefix can be delivered again. Keep the
execution ledger and deduplicate by stable identities. A saved Kafka locator
permits a fresh authorization attempt after Gateway restarts. A revoked
subject cannot redeem it. Existing signed object URLs remain usable until
their short expiry under the storage policy. Already delivered bytes and
committed model calls cannot be recalled. Recheck access before each
subsequent protected effect and before disclosure.

On chat replay, a present source must still be readable under its pinned
document contract, including when a cursor returns no new events. The
author's existing terminal-history exception applies only to a document
whose absence the store confirms. A revoked grant, a changed contract and
an unavailable authority cannot qualify as a deletion.

Observe `upload.inspect`, `upload.inspection.completed`,
`upload.promotion.reclaimed`, `upload.staging.cleanup_deferred`,
`upload.promotion.cleanup_deferred` and the Intake-to-Vision command trace.
Keep tokens, filenames, signed URLs, request bodies and document metadata
out of exported diagnostics. Verify deployments using the pipeline lifecycle,
embedding spaces and Vision Kafka smoke tests in `tests/e2e`. Use synthetic
data and isolated tenants for interruption and revocation tests.
When a Kafka command appears in the execution ledger but its span is
missing, check `tempo_discarded_spans_total` for trace size rejections.
The integration deployment keeps Gateway diagnostics at debug level
and dependency logs at info. It retains all three command spans and
their authorized Gateway effects within the existing trace size limit.
