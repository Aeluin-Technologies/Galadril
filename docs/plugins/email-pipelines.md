# Mail collection and publication

Utils 1.1.0 provides a read-only IMAP source, two isolated proposal algorithms
and an optional GOL publisher for managed accounts. The operator can enable
collection, document ingestion and GOL publication independently. Installing
the package grants no access to a mailbox.

## Configure a source

1. Follow the [Utils installation guide](../src/operations/utils_email.md).
   Activate the exact release and select an authorized account in Studio.
   Only the account ID enters the pipeline definition. Keep credentials at
   the connector boundary and use a vault-backed account for managed mode.
2. In Pipelines, add **Read incoming emails** (`utils.input.email`). The
   source uses group `email`, the JSON parser and the plugin's
   `schemas/avro/email.avsc`. Registry pins the source revision and mailbox.
   New objects match `email-ACCOUNT_ID-[a-f0-9]+\.json$`.
3. Publish and enable pipeline collection in the mailbox settings. Configure
   `UTILS_INGESTION_STORAGE_ORIGINS` for the deployment. Gateway checks
   provenance, permissions and the tenant/group binding before secondary
   resource admission.

The collector uses read-only selection and `BODY.PEEK`. Each finalized
attachment supplies a name, media type, immutable key and SHA-256 digest.
The primary JSON envelope commits those resources through SDK
`resource_links` version 1. Its `metadata.evidence_v1` and
`metadata.condition_fields_v1` supply search and routing fields. A storage
key cannot be substituted for an authorized Library document ID.

## Isolated proposals

Build the separate `//plugins:utils_proposal_linux` image. Supply the reviewed
digest to the [approval generator](../../plugins/utils/deploy/approval.py)
using `--proposal-image-digest`. Approve the exact artifact and publication,
then bind the step to the published `communication.mail` package. Each
algorithm takes one input from `record.raw_payload.metadata` and writes one
candidate under `algorithm_results`.

| Algorithm | Input field | Parameters | Output key and GOL entity |
| --- | --- | --- | --- |
| `utils.algorithm.message_observation` | `message_projection_v1` | Empty | `message_observation` → `Message` |
| `utils.algorithm.attachment_observation` | `attachment_projection_v1` | `index`, a zero-based integer from 0 to 31 | `attachment_observation` → `Attachment` |

The message projection contains the occurrence ID, Message-ID, subject
and source date. The date remains observed text. The external GOL Instant
stays null until an authorized conversion is available. The attachment
projection contains the occurrence ID and ordered names, MIME types and
digests. Neither projection includes raw bytes, storage locators, addresses
or credentials. Subjects and filenames can still be sensitive.

Earlier Avro records default both projections to null. The worker rejects
missing input, unknown fields and an absent attachment at the selected
ordinal. Route only applicable records to each step. An authenticated host
can compare an output with an independently reviewed command through
[commit_proposal](../../platform/plugin_sdk/README.md). These algorithms
have no commit, indexing, mail delivery or credential authority. The
existing drafting and sending adapters remain outside these bindings.

## Managed GOL publication

Set `publish_messages` in the operator's single-mailbox deployment to enable
creation from the connector's own authenticated records. The default is
false. Enabling it includes previously collected, unpublished occurrences
in that managed volume. Review the intended scope before enabling it.
This path processes the source directly and does not accept algorithm outputs.

The host needs [instance grants](../src/architecture/gol-instance-authorization.md)
for each entity and relation, including the mailbox. The connector cannot
grant itself permissions. Use the [record planner](../../plugins/utils/src/galadril_plugins/utils/sync/records.py)
to identify targets in a trusted provisioning workflow. The account UUID
is the namespace for correspondents and conversations. The message UUID is
UUIDv5 in the URL namespace over the UTF-8 string
`tenant/accountHex/folder/UIDVALIDITY/UID`. Its namespace covers
`occurrence`, `thread`, `attachment/index` and
`participant/correspondentUUID/role`. Each target uses UUIDv5 in its own
namespace over `create` for retries. These identifiers are selectors only.

The publisher checks the current mailbox and its installation, owner and
workspace, then verifies each target's generation and rechecks the account
before committing with expected revision zero. It records mailbox occurrences,
conversation membership, visible participants and attachment descriptors.
New messages distinguish To and Cc. Earlier records keep the combined
recipient role. No Bcc inference occurs. The original message and its parts
remain subject to separate ingestion and document controls.

Before creating a shared correspondent or conversation the publisher
searches the active symbol by exact UUID within the authorized installation.
Reuse requires a current definition, matching immutable key and, for a
correspondent, the same address. This preserves separately enriched names
and lets subsequent occurrences reuse migrated heads without submitting a
different payload under the original creation request ID.

## Associate a Library document

After collection and publication the trusted host can select an attachment
revision and an independently uploaded Library document for review. Call
[`associate_attachment`](../../plugins/utils/src/galadril_plugins/utils/sync/library.py)
with the scoped Gateway client, that `source`, the Library `document_id` and
a fresh `request_id`. Keep the original four inputs for retries. The
connector's finalized object key belongs to ingestion only.

The client checks the selected head and downloads the authorized file from
Gateway. A successful download can refresh Library retention. The body must
be nonempty, at most 32 MiB and match the attachment SHA-256. A revision
check protects the write that adds the document and its digest assertion.
Only the resulting revision is available for a separately authorized import.
Association grants no rights to the destination and starts no transfer.

## Recovery and evidence

| Failure | Durable evidence | Recovery |
| --- | --- | --- |
| IMAP disconnect or duplicate UID | Encrypted occurrence and cursor in one connector transaction | Resume after the highest committed UID. Cancellation discards late callbacks and waits for IMAP to close. Reject older UIDVALIDITY generations. Reconcile a server reset before reconnecting. |
| Interrupted attachment sequence | Encrypted per-ordinal receipt bound to occurrence and deployment destination | Validate digest and MIME type, then reuse the finalized part. Erase pending receipts atomically with the primary ingestion marker. |
| Lost Gateway upload acknowledgement | No confirmed receipt for that object | Reconcile externally. A retry can create another physical object. Business identifiers exclude staging nonces. |
| Rejected or interrupted GOL commit | One revision per accepted aggregate and a separate local publication marker | Restore authority or reconcile a changed definition. Replay the same requests. Mark published only after the whole occurrence succeeds. Partial commits can be visible. |
| Revoked mailbox or changed workspace | Gateway denial or mismatched connector namespace | Stop publication. Keep the dedicated volume isolated. |

The additive connector migration retains existing messages and cursors.
`ingested` records Gateway finalization, while `published` records confirmed
GOL commands. Neither confirms Intake delivery or Vision execution.
`//plugins/tests:utils_history_test` covers cursor and attachment recovery,
`//plugins/tests:utils_publication_test` exercises the SDK with simulated
Gateway responses, and `//plugins/tests:utils_proposals_test` invokes the
packaged worker contract. Separately qualify the provider, deployment,
live authorization, Avro delivery and Vision scheduling in the target environment.
