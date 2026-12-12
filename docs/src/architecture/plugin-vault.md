# Plugin vault

Gateway owns the keyring and the PostgreSQL vault. A plugin describes its needs
in its approved frontend business context. A declaration gives no authority
by itself. The plugin can retain an opaque reference and a revision. It never
receives an encryption key, a storage locator or an unrestricted read method.

## Declaration and purpose

The following example is the `vault` member of a business context.

```json
[
  {
    "slot": "annotation",
    "kind": "private",
    "purposes": ["create", "update", "human_read", "rotate"],
    "retention_days": 7
  },
  {
    "slot": "alias_key",
    "kind": "secret",
    "purposes": ["create", "update", "service_use", "rotate"],
    "retention_days": 30
  }
]
```

| Purpose | Current host effect |
| --- | --- |
| `create` | Enroll a UTF-8 value of 1 through 16,384 bytes. There is one current entry per scope. |
| `update` | Replace a value at the exact current revision. |
| `human_read` | Reveal only to the authenticated owner, for `private` or `restricted` slots. `secret` and `credential` slots cannot be read. |
| `service_use` | The trusted pseudonymization service accepts a `secret` slot with a dedicated standard Base64 key containing at least 32 random bytes. It returns a scoped pseudonym. The owner selects the identifier. |
| `rotate` | Authenticate and re-encrypt the value under the active host key. |
| `revoke` | Discard the encrypted value and preserve a tombstone with an incremented revision. |
| `delete` | Remove the current entry or tombstone and its retention record. |
| `document_inject`, `export`, `transmit`, `model` | Separate reserved purposes. No generic release sink is enabled for these purposes. |

An owner can revoke and delete even after the plugin is disabled. Authentication,
active identity, tenant view permission and an exact scope and handle remain
mandatory for both actions. Other operations also require current release
admission through Registry, tenant authorization through SpiceDB and Cedar,
and an exact declared purpose. Gateway rechecks activation before returning
private or derived data. Independent authorization services and PostgreSQL do
not share an atomic commit. A response already handed to a recipient cannot
be recalled.

## Owner endpoint

Send a JSON body to `POST /plugin-vault/v1` through the same authenticated
proxy as GraphQL. Browser cookie authentication requires the trusted origin.
The endpoint accepts at most 32 KiB. No secret belongs in a URL, a tool call,
a GOL field, a descriptor or a model prompt. Use server-issued UUIDs for the
installation and handle, and canonical nonzero UUIDs for workspace and resource.

```json
{
  "capability_id": "example.algorithm.catalog",
  "version": "1.0.0",
  "installation_id": "bb496cd3-d39c-41d0-ac18-45f2c37b45ff",
  "workspace_id": "05a292fb-7610-4807-a85a-49e643d42a79",
  "resource_id": "9dde068c-cf7e-4779-b479-f02f4cba7262",
  "slot": "annotation",
  "command": {"operation": "create", "value": "synthetic fixture"}
}
```

A successful create returns `{"reference":"…","revision":1}`. Preserve the
reference and revision outside logs. An owner with create authority can
recover the current handle after an interrupted request by sending
`{"operation":"recover"}` as the command on that exact slot. Recovery reveals
no value and cannot reactivate a revoked entry. All other subsequent commands include both
fields inside `command`. An update also includes `value`. A `pseudonymize`
command includes an `identifier` of 1 through 1,024 UTF-8 bytes. The two
nonmutating commands return the same handle with either `value` for
`human_read` or `pseudonym` for `pseudonymize`. The latter is unpadded Base64url
of HMAC-SHA256 over a versioned domain, the fixed-width scope digest, the
entry UUID and the exact identifier bytes. It remains stable across host
re-encryption. Changing the service key changes the pseudonym. Use dedicated
random keys to prevent dictionary attacks. Pseudonyms remain sensitive.

Responses carrying data are marked `private, no-store`. Invalid envelopes
and authorization, revision or storage failures return generic errors. A successful deletion returns a
final revision receipt, which cannot be used to recreate the entry.

## Isolation and persistence

The scope is a versioned SHA-256 digest of a canonical tuple of tenant,
owner, capability, release version, activation UUID, workspace UUID,
resource UUID and slot. The verified session supplies tenant and owner.
The workspace and resource are personal namespace coordinates. Using a UUID
here grants no access to the named instance, project or document. A new
activation has a separate namespace.

The current entry, retention deadline and metadata-only audit use forced RLS.
Every regular transaction installs tenant and scope with transaction-local
settings. AES-256-GCM binds tenant, scope, reference, revision, key identifier
and deadline as authenticated data. A fresh 96-bit random nonce precedes
each ciphertext and tag. Pengolo profile and signature envelopes share the
same encoding and retain their existing key and authenticated context.
Existing Pengolo template injection still uses its separate compiler grant.
A plugin handle cannot be substituted into that grant.

The adapter rechecks the predecessor revision and deadline under row locks and
commits the audit record in the same transaction. A lost audit write prevents
disclosure. PostgreSQL stores only the latest ciphertext. The audit retains
the tenant, pseudonymous scope, event and reference UUIDs, revision, purpose
and timestamp. The value and its digest never enter audit. Revocation and
deletion discard active ciphertext immediately. Database backups and WAL
follow operator retention policies.

The slot deadline is fixed at creation using `retention_days` (1 through 365,
default 30). Replacements and key rotations never extend it. Live checks
enforce the deadline even if cleanup is delayed. Every minute Gateway
reclaims at most 100 expired locators per worker, with cascading deletion.
The maintenance policy sees only expired locators and grants no envelope read.

## Key provisioning

Only Gateway consumes `GALADRIL_VAULT_KEYS`. The configuration is a JSON object
with an `active` key identifier and a `keys` mapping of up to 16 identifiers to
standard Base64-encoded 32-byte AES keys. Use independent random keys and
unique identifiers. The local bootstrap persists a development key. Kubernetes
reads the optional Secret `gateway-plugin-vault`, key `GALADRIL_VAULT_KEYS`.
Absence disables value operations while preserving erasure and retention.
An invalid configured keyring blocks startup.

To rotate, provision old and new keys on all replicas first. Then change
`active` and roll out Gateway. Use the authorized `rotate` command for live
handles, recording each returned revision. Retire a key only after all
dependent entries have been re-encrypted, removed or expired, and account
for backup restoration. No background job can decrypt values to rotate them.

## Qualification

The Gateway test target includes tamper checks for every envelope byte,
binding changes and malformed keyrings. Its PostgreSQL lifecycle test covers
two tenants, independent owners and namespaces, compare-and-set contention,
stale reads, rotation and old-key removal, disclosure restrictions,
pseudonymization, revocation, deletion, audit and expiration. Proxy contract
and bootstrap tests cover authenticated routing and development key stability.

The [BuildBuddy Gateway run](https://app.buildbuddy.io/invocation/50ed9276-e21c-4fca-aeb9-0625d46b8ebe)
passed both Gateway and the receipt tests, including the container-backed
vault lifecycle. The [Prism integration](https://app.buildbuddy.io/invocation/c54bf739-d22a-4baf-b9ab-8c7c525ee1d7)
exercised the owner route through the service stack. Deployments still need
their own key custody, rotation, retention and restore procedures.
