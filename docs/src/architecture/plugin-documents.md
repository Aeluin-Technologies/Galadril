# Private documents from plugin instances

An authenticated owner can request one confidential PDF from a current GOL
entity. Gateway binds private text during rendering. The response is the
download. No model tool receives the result or a reusable download capability.

## Preparing a release

1. Publish a plugin template through the [compiler catalog](document_compiler.md).
   Enable the document plugin, synchronize the template and obtain its exact
   template ID and version. The template must be published before submission.
   Its plugin ID must own the capability namespace. Gateway checks the digest
   against the bytes in the installed catalog, including the asset paths.
2. Declare a [business context](plugin-instances.md) with `documents` enabled.
   List each [vault](plugin-vault.md) slot as `private` or `restricted` with
   `document_inject`. Enrollment requires `create`. A slot may omit
   `human_read`. Credentials and service keys are ineligible.
3. Use a text variable named `vault_<slot>` for each private field. For example,
   `<<galadril:vault_annotation>>` in the installed TeX obtains the value
   from the owner's `annotation` slot. Include a separate `draft.tex` asset.
   This path does not mix legacy project or profile bindings with vault slots.
4. Save each value through the vault owner endpoint using the active revision,
   the personal workspace UUID and the entity UUID as the resource ID. Preserve
   only the returned opaque reference and revision. Refresh them after rotation.
   Never send private values in ordinary template variables. Those variables
   are part of the durable compiler submission.

## Requesting a download

Send an authenticated JSON POST to `/plugin-vault/v1`. Use a single top-level
`document` member. The following example illustrates the wire shape using
synthetic identifiers. The template must declare exactly the supplied vault
bindings. Each request creates a fresh compilation.

```json
{
  "document": {
    "installation": {
      "capability_id": "example.algorithm.sample",
      "version": "1.0.0",
      "revision": "310086b2-545c-4c80-babc-c1efd7bad4a7",
      "workspace_id": "c7725268-32bb-449f-b5a3-4f5796f36182"
    },
    "instance_id": "5704b75f-8060-456a-8aac-ab047dd2c007",
    "instance_revision": 2,
    "sources": [
      {"instance_id": "5704b75f-8060-456a-8aac-ab047dd2c007", "instance_revision": 2},
      {"instance_id": "22e8a68f-aa66-4a70-9957-2e5e47b8da79", "instance_revision": 5}
    ],
    "template_id": "fba523a37376d5e9d55f14fdad645311",
    "template_version": "f888e8c79e465a4602b33fb13649d9d83eb44e84cd5c52952bfcdd459c11de84",
    "bindings": [
      {
        "slot": "annotation",
        "reference": "425eecdf-b237-4386-860d-539d752af826",
        "revision": 1
      }
    ],
    "variables": {"title": "Sample report"}
  }
}
```

The required `sources` array identifies every reviewed entity and relation
used to prepare the document. Include up to 64 distinct records counting
the root. The root is always checked, so a root-only document may supply an
empty array. If listed, the root must have the same revision. Other records
cannot choose a different installation, owner, workspace or vault resource.
Gateway checks the supplied pins. It cannot infer the provenance of arbitrary
text entered into ordinary variables.

A template restricted to an execution context also needs a Pengolo
`project_id` inside `document`. The ID only selects the project to authorize.
It cannot change the vault namespace or the recipient. The current endpoint
supports personal workspace UUIDs. A shared GOL record does not implicitly
share an owner's private fields.

The request is limited to 32 KiB and 1 through 16 bindings. Private fields
must contain nonblank text without control characters. Gateway reserves 12 KiB
for names and escaped values inside the bounded authorization response. Raw
source overrides, caller-selected job IDs and publication destinations have
no representation. Successful responses are PDF attachments with
`Cache-Control: private, no-store`. Invalid or unavailable requests reveal
no field values or diagnostics.

## Admission and retention

Gateway checks the active release, revision, state and read permission of
every source, including access to its linked files and direct endpoints. Up to
four records are verified concurrently in the same workspace. Gateway then
issues an in-memory lease with a fresh generation.
The compiler validates the immutable template and ordinary variables before
queuing. Only the authenticated compiler binding callback can consume the
lease's substitution right, once. Gateway rechecks template permission,
installed content, current GOL authority and exact live vault revisions.
Each disclosed field commits a separate metadata-only `document_inject`
audit event under row-level security. A missing audit write prevents release.
The renderer escapes the text for TeX.

The owner request waits up to 50 seconds, bounded by the authenticated
session lifetime. Completion, cancellation or timeout drops the lease.
Callbacks must reach the Gateway replica holding it. A restart loses the
lease and requires a fresh request. The compiler checks authority during
rendering and before PDF storage. Gateway checks all source
revisions, file access and handles immediately before retrieving the PDF and
again after retrieval. It revalidates the session before returning bytes. Independent systems do not commit atomically.
A subsequent revocation cannot recall a delivered file.

The normal compiler object lifecycle applies to the unbound input and final
PDF, including cleanup after the seven-day job window. The vault retention
deadline controls field use independently. This route never promotes the
result to the Library, indexes it, attaches it to chat or creates an archive.
A separately reviewed redacted projection needs its own publication decision.
This route does not implement legal holds or automatic redaction. Process
memory in the compiler and transport contains plaintext while rendering.

## Deployment and verification

Apply Gateway migration `202612130008_plugin_document_audit.sql` and deploy
Gateway before the updated compiler. The callback now carries the template
version. Earlier callbacks cannot bind a plugin vault field. Configure the
existing compiler workload binding key and Gateway vault keyring independently.

The targets `//platform/document-compiler:security_test`,
`//services/document-compiler:transport_test` and
`//services/gateway:gateway_test` cover substitution, persisted submissions,
revision checks, vault permissions and audit persistence. The transport test
uses a controlled renderer and authority with real gRPC, S3 and libSQL.
Qualification of the complete owner request requires a deployed compiler,
published template, active GOL instance and a real isolated TeX worker.

The networkless Linux target `//tests/e2e/law_document:pdf_test` discovers
the installed administrative litigation letter through the package registry.
It seals the same tenant-scoped bytes as Gateway, submits the ordinary fields,
checks the queue boundary, runs the production supervisor and isolated worker,
and verifies one occurrence of each synthetic marker on the only PDF page.
It rejects stale pins, outsider access and downloads after revocation. Test
adapters replace external object storage and authorization. The nested Docker
executor used for `//tests/e2e:official_plugin_instances_test` has previously
refused the mandatory Landlock policy. That test exercises the owner request
and refusal paths separately. Neither target relaxes worker confinement.
