# Mail collection and communication records

The optional Utils plugin collects messages and attachments from IMAP.
Its `utils.input.email` release owns the `communication.mail` ontology,
the versioned email record and the declarative mailbox settings. The
standard Studio image serves every tenant. The mailbox interface appears
when Gateway authorizes the active release for the current user.

## Approve and install

1. Build the Utils worker image on BuildBuddy. Pin the reviewed image by digest.
2. Generate and review the Registry catalogue. The release includes the source
   artifact digest, its self-contained Avro schema, the declarative Studio
   descriptor and the operator-reviewed marketplace metadata.
3. Apply the Utils deployment overlay and reload the operator catalogue in
   Registry. A tenant administrator reviews the marketplace entry and confirms
   activation of the exact approved release. The activation uses the existing
   `setExecutableCapabilityActivation` operation. Pin `expectedReleaseSha256`
   to the reviewed catalog entry. The optional `deployment_name` is a public
   installation label. Never enter an account or secret in that input.
   Subsequent changes use the current activation revision.
4. Publish version 1.2.0 of the `communication.mail` package from Utils 1.1.0.
   Provision the workspace, source, resource grants, Mailbox clearance and vault
   policies described in the [communication model](../../../plugins/utils/src/galadril_plugins/utils/ontologies/README.md).
   Follow the [managed worker configuration](../../../plugins/utils/README.md).
5. Verify the mailbox panel from an authorized user session. Deactivation
   withdraws discovery and denies new operations without changing historical
   records or deleting connections.

Generate the full Registry catalogue from the reviewed image digest. Set
`UTILS_WORKER_DIGEST` to the OCI manifest digest including its `sha256:`
prefix. Omit `--existing-catalog` when provisioning an empty catalogue.

~~~sh
uv run --package galadril-plugin-utils python plugins/utils/deploy/approval.py \
  --image-digest "$UTILS_WORKER_DIGEST" \
  --existing-catalog < /operator/executable-capabilities.json \
  > /release/executable-capabilities.json
~~~

For isolated proposals add `--proposal-image-digest "$UTILS_PROPOSAL_DIGEST"`
with the independently reviewed worker image digest. Approve and activate
`utils.algorithm.message_observation` and `utils.algorithm.attachment_observation`
separately. Their inputs are restricted to the corresponding versioned metadata
projections. Omitting this option leaves existing approvals untouched and adds
only the source release. The collector digest never selects a proposal image.

Review the generated JSON before installation. If an already approved version
needs a different artifact or descriptor, publish a new release. Saved pipeline
and ontology revisions retain their history. To move a pipeline from an
unmanaged source to the approved Utils release, save and explicitly publish
a new revision with the active source selected. An older publication keeps
its original release reference and may fail current admission checks.

The Compose overlay is `infrastructure/docker/utils-email.yaml`. Set
`GALADRIL_EXECUTABLE_CAPABILITY_CATALOG` to the approved Registry catalogue,
`GALADRIL_EXTENSION_SERVICES_FILE` to the operator-owned Gateway bridge
file and `GALADRIL_UTILS_IMAGE` to the worker image reference.

For Kubernetes, use `plugins/utils/deploy`. Supply the
`galadril-executable-capabilities` ConfigMap with the
`executable-capabilities.json` key and the `galadril-extension-services`
ConfigMap with the `extension-services.json` key. The plugin descriptor and
Avro schema mounts belong to the overlay. Keep the worker disabled until its
credentials and activation are in place. Recreate or roll Registry and
Gateway after replacing their startup configuration.

## Scope the callback identity

The bridge file is a versioned operator allowlist. Gateway reads it from
`EXTENSION_SERVICES_FILE`. Each entry pins the endpoint, credential file,
capability, version, resource, input group, issuer and callback actor.
An empty services list leaves the private bridge disabled. Review every
action when deploying a new version. Studio can request only the subset
in `read_actions` automatically when mounting a view. A missing grant
hides the affected release. The service must still check the authenticated
caller's rights for each account and operation.

```json
{
  "version": 1,
  "services": [
    {
      "url": "http://127.0.0.1:8095",
      "key_slot": 0,
      "binding": {
        "protocol": 1,
        "capability": "utils.input.email",
        "version": "1.1.0",
        "resource": "mailbox",
        "group": "email",
        "issuer": "service:utils",
        "read_actions": ["consent_providers", "resource_options", "settings_accounts", "settings_account_grants"],
        "allowed_actions": [
          "consent_providers",
          "consent_begin",
          "consent_complete",
          "resource_options",
          "settings_accounts",
          "settings_discover",
          "settings_validate",
          "settings_create",
          "settings_update_identity",
          "settings_update_servers",
          "settings_update_collection",
          "settings_rotate",
          "settings_test",
          "settings_sync",
          "settings_reveal_login",
          "settings_account_grants",
          "settings_grant",
          "settings_delete"
        ],
        "actor": { "tenant": "configured-tenant", "user": "configured-user" }
      }
    }
  ]
}
```

This example uses the Compose endpoint and mount path. The Kubernetes overlay
uses the service URL `http://utils-email:8095`. Replace each former `key_file`
with a numeric `key_slot` from 0 through 31. Mount its key read-only at
`/run/galadril-extension-keys/<slot>/service-key` in Gateway and set
`EXTENSION_SERVICE_ORIGIN_<slot>` independently to the exact approved URL.
Both overlays provision slot 0. Keep the parent directories operator-owned. The bridge credential selects a single
configured callback identity. The actor must be a live tenant member with
the intended ingestion permissions. Align the worker's ingestion configuration
with that actor. Gateway rejects a callback for any other principal. Studio
actions use the authenticated user and the bridge selected for the exact
tenant and release. The worker checks account permissions.

Generate the private worker configuration once with `//plugins:utils_init`
in an authorized environment. Keep the service key and encryption keyring
private and mount them read-only with access limited to the intended service
identity. Give mailbox SQLite a separate persistent data directory.

The Kubernetes overlay uses `utils-email-private` for worker secrets and
`utils-email-service-key` for the scoped service key. Gateway and Scribe
receive the service key for the private bridge callbacks and document parser.
Only the worker receives its mailbox encryption keyring. Standalone accounts
still use it for credentials. The [managed deployment](../../../plugins/utils/README.md#managed-deployment)
uses a dedicated database and authenticates a password account with the
central vault. The operator pins the GOL owner, mailbox, installation,
activation and workspace. The owner enrolls a JSON login object in the
credential slot using the private SDK. A plain password string is invalid.
Keep the credential bridge key separate from the extension service key.

| Setting | Purpose |
| --- | --- |
| `UTILS_DATABASE_PATH` | Persistent mailbox SQLite database |
| `UTILS_MAILBOX_FILE` | Optional private managed account deployment descriptor |
| `UTILS_KEYRING_FILE` | Private encryption keyring |
| `UTILS_SERVICE_KEY_FILE` | Private service authentication key |
| `UTILS_GATEWAY_URL` | Internal Gateway origin for live authorization |
| `UTILS_SCRIBE_URL` | Private Scribe document parser |
| `UTILS_OAUTH_CLIENTS_FILE` | Optional private provider application settings |
| `UTILS_INGESTION_FILE` | Optional private tenant ingestion configuration |
| `UTILS_INGESTION_STORAGE_ORIGINS` | Allowed origins for Gateway-issued storage uploads |
| `UTILS_ALLOWED_NETWORKS` | Optional specific network ranges approved by the operator |

## Connect a standalone mailbox

1. Open **Plugin catalog → Installed plugins → Utils → Open configuration** and select **Connect an email account**.
   The wizard discovers candidate servers from the address, then lets you
   confirm the IMAP endpoint and optional SMTP settings. It validates the
   endpoints before the credential step. Enter a provider-supported password
   or app password in the Studio credential prompt, or use an OAuth consent
   option when the operator has configured it.
2. Select the connection to configure identity, rotate credentials, test
   the connection or grant account access. Studio shows the actions allowed
   for that account. The worker rechecks those rights on every request.
   SMTP endpoint configuration supports connection settings. This release
   collects mail and attachments over IMAP.
3. Select folders and choose either all available messages or new messages
   only. The worker opens folders read-only and uses `BODY.PEEK`. Removing a
   local connection leaves the provider's messages in place.
4. Configure the pipeline source as described below, publish the pipeline
   and enable pipeline collection in the mailbox settings.

Passwords and refresh tokens are write-only. The account audit records
access to the username and authentication method. Pipeline definitions
carry only the non-secret connection identifier. OAuth
provider configuration stays in `UTILS_OAUTH_CLIENTS_FILE`. In Compose,
set `GALADRIL_UTILS_OAUTH_CLIENTS_FILE` to the mounted container path, such as
`/run/galadril-utils/oauth-clients.json`. In Kubernetes, mount the file in
`utils-email-private` and set `UTILS_OAUTH_CLIENTS_FILE` in
`utils-email-settings`, for example to `/run/utils-private/oauth-clients.json`.
Register the exact redirect URI `https://<dashboard-host>/settings/email`
on the provider application. To enable the trusted consent controls,
set the public Studio runtime variable `NUXT_PUBLIC_EXTENSION_CONSENT`
(in Kubernetes, the optional `galadril-studio-runtime` ConfigMap).
Use the exact provider client ID and scope registered on the worker.

```json
[{"capabilityId":"utils.input.email","version":"1.1.0","route":"/settings/email","provider":"google","clientId":"PUBLIC_CLIENT_ID","scope":"https://mail.google.com/"}]
```

Never include the private client secret. Without a matching pin Studio
suppresses the provider controls. For Microsoft use `microsoft` and
`offline_access https://outlook.office.com/IMAP.AccessAsUser.All`.
Studio reconstructs the provider request, checks the single-use return
against the tenant, user, entry and activation, and clears the query
before submitting the code. IMAP requires verified TLS and validates the endpoint against
the operator's network policy. Google OAuth uses its IMAP mail scope.
Microsoft uses delegated IMAP and offline access. Verify provider and
organization requirements before adding an account.

The first observed UID boundary determines which messages are historical.
A change in `UIDVALIDITY` opens a new collection window. Explicitly enable
historical ingestion to include messages collected before the initial boundary.
The worker finalizes each authorized attachment before publishing the primary
message envelope. Use Intake and pipeline status to verify Kafka delivery and
downstream persistence separately from mailbox synchronization.

## Publish a mailbox source with attachments

Generate one source for the account ID displayed by the connector. Use the
32 lowercase hexadecimal digits of the mailbox ID and the name of the
first consuming step. The generator reads the installed Utils manifest and
writes only a source declaration. It needs no mailbox credential.

```sh
uv run --package galadril-plugin-utils python plugins/utils/deploy/ingestion.py \
  --mailbox "$MAILBOX_ID" --consumer message
```

In the pipeline definition, use the result as one entry in `sources`.
The consumer named `message` must include `mail` in `input_from` and use
`communication.mail::Message` as its `gol_transfer_symbol_key`. Bind that
symbol on the consuming block in the approved `communication.mail` package.
Review and publish the resulting revision. Keep a single matching active
route per mailbox. Regenerate both matchers when changing accounts. A
pipeline with only the primary matcher cannot ingest attached messages.

The primary JSON envelope is limited to 768 KiB. Only this object can
trigger the pipeline. The secondary contract accepts up to 32 separately
inspected parts per message, each at most 12 MiB, named with the mailbox,
occurrence and a zero-based ordinal. The supported part formats are plain
text, CSV, PDF, PNG, JPEG and WebP. An unsupported part stops delivery of
that occurrence before the collector advances its checkpoint. The
declaration belongs to the pipeline revision and leaves the Utils 1.1.0
approval and package identity unchanged.

When authorizing secondary document extraction, the operator must populate
`related_resource_bindings` and `ingress_floors` in the Gateway GOL runtime
profile for the exact tenant and group. The binding selects the trusted issuer
`service:utils` and the approved target `documents.attachments::Attachment`.
An absent binding fails closed. See the [pipeline source contract](../../plugins/email-pipelines.md).
