# Read-only Mail ingestion

The Utils plugin collects messages and attachments from IMAP mailboxes. It
publishes the `communication.mail` ontology package and the
`utils.input.email` pipeline source. Thread analysis, reply generation, SMTP
sending, tracking and interactive Mail tools are deferred. Historical data and
ontology revisions remain subject to the existing access rules.

## Connect a mailbox

1. In **User settings → Email** (`/settings/user#email`), add an account. Use
   a provider-supported password, app password or OAuth consent. SMTP settings
   are optional. The connection test verifies IMAP access.
2. Select the folders to collect and choose either all available messages or
   new messages only. The IMAP worker opens folders read-only and uses `BODY.PEEK`
   so that collection leaves message flags unchanged. Removing a local
   connection leaves the provider's messages in place.
3. In Pipelines, add **Read incoming emails**, select the connection and publish
   the pipeline. The connector uses the JSON parser with the versioned
   `schemas/avro/email.avsc` schema. Enable ingestion for the mailbox.

The first observed UID boundary determines which messages are historical. A
change in `UIDVALIDITY` opens a new collection window. Explicitly enable
historical ingestion to include messages collected before the initial boundary.
The worker finalizes any authorized attachment uploads before publishing the
canonical message envelope. Use the Intake and pipeline status to verify Kafka
delivery and downstream persistence separately from mailbox synchronization.

## Access and credentials

Pipeline visibility grants no access to a mailbox. The connection owner grants
access to active users of the same tenant. Gateway checks live identity and
source authorization before accepting uploads. Stored mailbox credentials are
write-only and do not enter pipeline definitions. Only the worker receives its
mailbox encryption keyring. Gateway and Scribe use the private service key for
requests that require it, including Scribe's authenticated ingestion parser.

IMAP requires verified TLS and validates the endpoint against the operator's
network policy before connecting. Google OAuth uses the provider's IMAP mail
scope. Microsoft uses delegated IMAP and offline access. Configure a confidential
provider application with the exact public redirect URI
`https://<dashboard-host>/settings/email`. The deployment stores `client_id`,
`client_secret` and `redirect_uri` in a private `UTILS_OAUTH_CLIENTS_FILE`.
Gmail without an OAuth application may require an app password, subject to the
account and organization policies.

## Provision the worker

Generate private worker configuration once.

```sh
bazel run //plugins:utils_init -- /absolute/private/utils-email
```

Keep the service key and encryption keyring private, owned by worker UID/GID
1000 and mounted read-only. Configure a separate persistent data directory for
the mailbox database. The standard Compose setup includes the Utils worker on
loopback with no public port. See the [local CLI guide](../../../infrastructure/dev/README.md).

The Kubernetes base expects `utils-email-private` for worker secrets and
`utils-email-service-key` for the scoped service key. Bind the reviewed image by
digest. Place non-secret configuration in the `utils-email-settings` ConfigMap.

| Setting | Purpose |
| --- | --- |
| `UTILS_DATABASE_PATH` | Persistent mailbox SQLite database |
| `UTILS_KEYRING_FILE` | Private encryption keyring |
| `UTILS_SERVICE_KEY_FILE` | Private service authentication key |
| `UTILS_GATEWAY_URL` | Internal Gateway origin for live authorization |
| `UTILS_SCRIBE_URL` | Private Scribe ingestion parser |
| `UTILS_OAUTH_CLIENTS_FILE` | Optional private provider application settings |
| `UTILS_INGESTION_FILE` | Optional private tenant ingestion configuration |
| `UTILS_INGESTION_STORAGE_ORIGINS` | Allowed origins for Gateway-issued storage uploads |
| `UTILS_ALLOWED_NETWORKS` | Optional specific network ranges approved by the operator |

See the [pipeline source contract](../../plugins/email-pipelines.md) for mailbox
selection, source publication and attachment provenance.
