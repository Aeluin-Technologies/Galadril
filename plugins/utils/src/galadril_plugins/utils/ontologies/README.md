# Communication records

Utils 1.1.0 owns a single release for collection and workspace pages,
`utils.input.email`. Its version 1.2.0 GOL package publishes
[communication.mail](mail.gol) as the primary module. Studio and the SDK
use local names in that module. A declaration gives no account, message,
document or connector permission. The optional proposal capabilities have
separate release approvals and receive only a bounded input projection.

## Record boundaries

| Record | Identity and evidence |
| --- | --- |
| MailboxAccount | Immutable compact account UUID, connection settings and current vault handle and revision. Authentication material and login stay in the vault. |
| Message | An observed original. A provider Message-ID may repeat. The collector supplies a separate occurrence identity. The untrusted date header is preserved in `source_date`. Proposals leave the external Instant null until a checked conversion is available. |
| MessageOccurrence | Account, folder, positive UID validity and UID. Mailbox-local observations stay separate from the original message. |
| Attachment | A MIME part qualified by its message, ordinal-derived key and SHA-256. A Library document requires an independent authorized link. |
| Conversation | An account-scoped thread reference. Each ConversationMessage edge associates one authorized message. MessageInReplyTo retains the independently observed reply chain. |
| Correspondent | An account-scoped identifier and observed address. MessageParticipant assigns a sender, recipient, copy or blind-copy role in the context of one message. |
| MessageObservation | A derived assertion with its own identity, revision and source message. It does not modify the source. |
| DeliveryEvent | An account, message, outcome and event time. An event records an observation. It cannot authorize submission or a retry. |

Use GOL body document links and field assertions for verified Library evidence.
A fingerprint alone does not establish a right to access the corresponding
bytes. Keep provider cursors and retry bookkeeping with the connector.

## Authority and compatibility

Use the approved workspace and provision each concrete entity and relation
with its own trusted source and grants. New mailbox entities and participant
and conversation links require `mailbox_owner_subject` for reads alongside
the ordinary write grant. Their primary `read_access` binding keeps the owner
restriction. The additional `read_access_guard` requires the standard read
permission. A Registry without operation guards cannot produce an admissible
instance route for these symbols. Transfer requires both read checks and
the independent transfer permission. The Message and MessageInReplyTo permissions remain
independent. Message fields and the new mailbox fields require Confidential
clearance with the Mailbox compartment. Metadata, transfer and document checks
still apply. No cross-workspace grant follows from equality of an address,
a Message-ID or a digest.

The `mailbox_credential` slot requests 90 days of retention, scoped to a
personal account resource. The declared purposes exclude human retrieval,
export, document injection and model disclosure. The operator must authorize
each use separately. Rotating a key does not extend the enrollment deadline.

Module versions remain 1.0.0 to preserve existing import contracts. The
[delivery companion](delivery.gol) and former document and address projections
remain available to pinned consumers. Their identifiers do not designate
workspace records. The workspace uses the primary module because the public
instance contract resolves only its local entity and relation names. No
companion data is copied automatically. When publishing the new package,
review the generation change and migrate each existing pinned instance
through the authorized revision API. Recheck stricter field clearance before
switching consumers. Historical ESKG references retain their original pins.
