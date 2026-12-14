# Utils communications

Utils ships one distribution. Incoming mail, replies and delivery share the
mailbox identity, authorization, message lineage and connector lifecycle.
The [manifest](src/galadril_plugins/utils/plugin.json) describes the release.
No business plugin dependency is needed.

| Context | Responsibility |
| --- | --- |
| [Accounts](src/galadril_plugins/utils/accounts) | Discovery, onboarding, delegated login, GOL configuration and migration |
| [Connectors](src/galadril_plugins/utils/connectors) | DNS admission, TLS, scoped authentication, MIME and protocol adapters |
| [Synchronization](src/galadril_plugins/utils/sync) | IMAP checkpoints, deduplication, authorized ingestion and GOL publication |
| [Directory](src/galadril_plugins/utils/directory) | Correspondent lookup under independent mailbox rights |
| [Outgoing](src/galadril_plugins/utils/outgoing) | Draft constraints, signatures and delivery observations |
| [Pipelines](src/galadril_plugins/utils/pipelines) | Bounded transformations and proposal contracts |
| [Ontologies](src/galadril_plugins/utils/ontologies) | Mailbox, message, observation and delivery semantics |

The existing service composes these contexts. The SQLite adapter still owns
operational history, encrypted payloads, response workflows and delivery
claims. The managed connector uses GOL as its account configuration authority.
It stores only a namespace marker in the former local credential column.
The [legacy configuration](../../docs/src/operations/utils_email.md) remains
available on separate volumes for accounts awaiting qualification.

## Managed deployment

1. Approve the exact release and its business context. Activate it, publish
   the GOL package and arrange the account and source permissions through
   the trusted host. Reserve a UUID for the mailbox. Installation alone grants
   neither account access nor permission to send mail.
2. Enroll a password login through the owner's
   [vault](../../docs/src/architecture/plugin-vault.md) using the
   `mailbox_credential` slot and the account UUID as resource. The UTF-8
   value is a JSON object with `username`, `password` and `auth` set to
   `password`. Use a private enrollment client such as
   `GatewayInstances.enroll_credential`. Keep that value out of the editor,
   plugin manifest, command arguments, telemetry and any tool or prompt.
3. Create a `MailboxAccount` with that UUID, its lowercase compact hexadecimal
   form as `account_id`, ordinary connection settings, `auth` set to
   `password`, and the returned reference and revision. The trusted host can
   use `Mailbox.body()` to serialize settings with canonical decimal integers.
   After credential rotation, commit the new handle at the current GOL revision.
   A stale handle must fail until both updates agree.
4. Configure the private credential bridge for the exact tenant, user,
   workspace, resource, slot, workload and destinations. Use `synchronize`
   for the IMAP host and port and `submit` for SMTP. Use a separate workload
   key and client identity. Never mount either in Scribe or proposal workers.
5. Set `UTILS_MAILBOX_FILE` on a dedicated worker with an empty database or
   a verified migration target. Continue to provide the worker's existing
   keyring for message state, the extension service key and the explicitly
   authorized ingestion configuration. The managed worker accepts a single
   personal mailbox. Run one worker per independent deployment.

The private file follows
[MailboxDeployment](src/galadril_plugins/utils/accounts/deployment.py).
Its `settings` field uses the public
[InstanceSettings contract](../../platform/plugin_sdk/README.md). Include
the exact approved context, HTTPS GraphQL URL, authenticated tenant and
actor, capability `utils.input.email`, version, durable installation ID,
current activation revision and workspace ID. Set `account_id` to the
hyphenated account UUID. Set `token_file` to the rotating owner delegation
and `workload_key_file` to the independent credential key. For the required private mutual TLS listener
configure `bridge` with `origin`, `ca_file`, `certificate_file` and
`private_key_file`. Use a different origin from the public GraphQL service. Configure the
Gateway workload region and exact credential grants as specified in the vault guide. Set `publish_messages` to true only
after authorizing the [publication policy](../../docs/plugins/email-pipelines.md).

The worker checks the live GOL scope before using connector state. An older
revision, different installation, different workspace, address, IMAP server
or initial collection policy cannot replace an existing checkpoint. A changed
revision invalidates pending draft approvals. Host authentication runs on the
existing TLS socket after network admission and pins both the account and
credential revision. Login denial never opens the legacy credential path.
The extension HTTP route retains its ingestion allowlist. The SMTP adapter
does not give a plugin or model a new send operation.

## Moving a private account

The trusted operator can call
[AccountImport](src/galadril_plugins/utils/accounts/migration.py) from a
private maintenance process. Stop collection, settle pending drafts and
ingestion, and use a standalone offline SQLite backup without a WAL or
journal. Record the original account ID, reserve a new authorized GOL ID and enroll
the credential separately for the destination ID. Update account selectors
in pipeline configurations before resuming collection.
The import never reads the old credential column.

1. Call `AccountImport.inspect(snapshot, deployment, revision, handle, source_id=original_uuid)`
   outside the event loop. Review the ordinary configuration, folder
   cursors and historical boundaries. The import rejects shared accounts,
   stale revisions, mismatched owners and outstanding work.
2. Prepare a new empty `ConnectorStore`. Review the current definition from
   `deployment.gateway(http).describe("MailboxAccount")` and retain the
   request UUID for retries. Use a dedicated authenticated client.
3. Call `await plan.publish(http, definition, request_id, target)`. It commits
   a create at revision zero, reads the saved record back and installs the
   verified projection and checkpoints in one local transaction. Compare
   cursor values with the plan before starting the new worker.
4. If interrupted, reconcile the original request and check the target
   before retrying. GOL and SQLite do not share a transaction. Replay only
   the identical command against the same deployment. An occupied target
   rejects bootstrap. Preserve the source backup under its retention policy.

Historical messages, tracking, delivery records and drafts remain in the
original store. The import does not replay history, grant access, or migrate
OAuth refresh tokens. OAuth, shared mailbox ACLs and directory lookup still
use the legacy deployment. Do not start both collectors on the same mailbox.

## Verification

The BuildBuddy targets `//plugins/tests:utils_accounts_test` and
`//plugins/tests:utils_e2e_test` cover an offline SQLite migration with a
simulated Gateway, namespace and revision rejection, network denial before
credential use and local TLS protocol fixtures. The fixture login adapter
records operation and revision bindings. Full Gateway, credential workload
and provider qualification requires a separate deployment.
