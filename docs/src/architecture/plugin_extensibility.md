# Plugin extensibility boundary

Galadril can deploy the same host binaries and Studio image across tenants.
A compatible plugin supplies versioned artifacts, metadata and deployment
configuration. Registry records operator approval and tenant activation.
Gateway authorizes each disclosure and invocation for the current actor.

## Audit of production boundaries

| Area | Coupling examined | Host boundary and deployment owner |
| --- | --- | --- |
| Python distribution and imports | A shared namespace previously bundled discovery, validation, ingestion and both official implementations. | [Plugin SDK](../../../platform/plugin_sdk) owns manifest and validation contracts. [Plugin runtime](../../../platform/plugin_runtime) owns discovery, loading and generic execution support. Law, its two specializations and Utils are independent distributions under [plugins](../../../plugins). |
| Registry, GOL and Protobuf | Implementation loading, artifact selection, activation, schema publication, cross-package imports and reserved authority. | Registry resolves exact operator-approved releases and tenant activations through the [Registry v1 contract](../../../schemas/registry/v1/registry.proto). GOL source and imports go through the [existing ontology lifecycle](plugin-ontologies.md). Operators own authority maps, classification floors and authorized targets. |
| Gateway, GraphQL and authorization | Mail-specific routes and payload interpretation, callback principals, resource selection and document delivery. | The private extension bridge rechecks its credential, operator pin, active release and live actor permissions. Gateway verifies secondary resource provenance and controls destination, admission and settlement. Studio discovery and operations use the same release authority. |
| Intake, Avro and ingestion | Schema packaging, content type, source selectors, upload delegation, retries and routing. | Intake validates the selected source and wire schema. The optional Utils deployment supplies its own Avro schema. The connector owns polling, provider behavior and source checkpoints. |
| Vision and GOL effects | Evidence projection, condition evaluation, isolated execution, resource resolution, replay and downstream privileges. | The host reads versioned evidence and condition fields and evaluates generic rules. Registry and the runtime pin executable artifacts and approved projections. Gateway and Vision verify effect provenance, permits and settlement. |
| Scribe and retrieval | Toolsets, model aliases, Skills, team profiles, ingestion extraction and late document binding. | Scribe loads trusted extensions through the generic runtime and uses admitted tools and profiles. The private document parser remains generic. Retrieval and model bindings use capability and version, and Gateway controls delegated access. |
| MCP and client packaging | Legal search, provider namespaces, client manifests and provider credentials. | Workspace MCP is the base service. The administrative litigation extension supplies a French legal provider and builds its own ChatGPT client archive. The operator chooses provider versions, OAuth namespaces and credentials. |
| Studio and authorization state | Mail-specific settings, route selection and pipeline authoring. | The single Studio image renders a live, authorized UI catalogue. Plugin-independent pipeline controls read presentation metadata and use the registered resource selector. Utils supplies the declarative mailbox views and service operations. |
| Bazel, Cargo, Python, OCI and deployment | Direct and transitive dependencies, runfiles, image layers, Compose and Kubernetes defaults. | Closure tests inspect production inputs. OCI tests inspect the built layers and the Studio bundle. Core runs with an empty plugin inventory. The optional deployments supply reviewed artifacts, contracts and secrets. |

Security configuration can reserve business identifiers. For example, a GOL
compartment floor or an existing SpiceDB relation remains an operator policy
even when the implementation is absent. Removing a plugin leaves historical
revisions, ownership and effect receipts under their original policies.
Registry activation checks prevent new use of a retired binding.

## Related resources and effect admission

A connector can commit a primary object with a versioned `resource_links`
envelope that describes secondary objects. Utils uses this shape to bind
authorized uploads of message attachments to one primary ingested message.
Gateway uses the admitted object's tenant, owner, raw group, object name and
revision to validate the envelope and the selected secondary object. The
request must match the operator's `related_resource_bindings` entry for that
tenant and group, including the service issuer and GOL target. Gateway checks
current permissions, the IFC label and the committed digest before issuing
a transfer grant. The receiver settles the exact authorized bytes. The
mailbox MIME envelope and attachment extraction remain in Utils.

General document delivery uses the existing GOL effect and authorization
flow. A plugin selection is input to admission. The host chooses the
approved purpose and destination, confirms the exact effect and records
settlement. There is no implicit migration of stored records or published
pipeline and ontology revisions. For example, a historical source may need
an explicit, reviewed mapping before it can supply the new condition fields
or related resource envelope.

## From publication to Studio

The [Plugin API](galadril_plugin_api.md#studio-extensions) defines the UI
descriptor and how it attaches to a release. Studio refreshes the catalogue
for the current tenant and actor and mounts authorized entries through
generic routing and shared components. On a tenant or session transition it
disposes of the previous view, forms and requests. Each server operation
checks the current activation revision and permissions even when an older
view is still open.

Studio renders every contribution from a closed declarative schema.
The platform owns components, navigation, credentials and the action client.
The same constraints apply to first-party, third-party and community
publishers. Plugin metadata cannot supply code, templates, styles or
external content. The [marketplace](galadril_plugin_api.md#plugin-marketplace)
discloses approved release metadata separately from active UI and exposes
activation only to an authorized tenant administrator after confirmation.

## Qualification

Use the repository's pinned BuildBuddy configuration for architecture and
integration checks. The relevant evidence spans several independent tests.

- `//tests/architecture:all` compares packaged and plugin-free closures,
  starts the runtime with an empty plugin namespace and inspects
  content-addressed OCI layers.
- `//tests/e2e/fixtures/signalprobe:all` and
  `//tests/e2e/fixtures/signalprobe_mcp:all` exercise independently named
  plugin artifacts and their execution and transport boundaries.
- Registry and Gateway tests cover exact-version resolution, inactive and
  revoked releases, artifact substitution, release pins and actor
  authorization. Gateway effect tests exercise related-resource admission.
- The Registry/Gateway authorization scenario uses a neutral Signalprobe
  descriptor to exercise activation, denied membership and revoked UI through
  the existing Registry contract. It submits the same reviewed ZIP under
  two tenants and checks that only the owner can discover its private
  listing. Both tenants see the global release.
- Studio browser qualification uses the same built app with different
  catalogue and session responses. It checks absence, authorized discovery,
  permission denial, revocation, tenant switching and a neutral contribution.

Closure, fixture and browser tests do not by themselves establish that a
production tenant has been migrated. Qualify deployment-owned pins, storage,
identity, OAuth callback origins and the actual connector before rollout.
Qualification of the generic vault, persistence migrations and arbitrary
third-party workloads remains separate.

## Private inputs and late document binding

The claimant's name, address and other private profile fields must be entered
through a dedicated private form, not chat messages, `ask_user` answers, prompts
or generated tool arguments. The administrative litigation template separates
`information.tex`; this is an injection point, not an encrypted storage facility.
An encrypted generic vault and its authorization/rendering integration remain
to be implemented.

The vault is a host capability available to registered plugins. Store entries
under verified tenant, owner, optional project, plugin namespace and schema
version. Encrypt authenticated payloads using maintained cryptographic libraries,
random nonces, deployment-managed keys and an explicit key version. Bind the
entry's security context to the authenticated encryption. Neither the ciphertext
database nor the plugin bundle stores the encryption keys. Support revision
checks, revocation/deletion and key rotation without changing stable references.

Plugins can declare private input schemas and required document bindings. This
declaration grants no access. Distinguish write, human-read, use-for-render and
export rights. A model-executed plugin has no generic plaintext read right. The
normal Scribe path receives neutral party tokens and no vault credentials or
plaintext values. Keep record IDs and binding grants outside its context where
possible; an opaque reference alone is never authorization.

```mermaid
flowchart LR
    U[Private user form] --> V[Encrypted vault]
    S[Scribe: neutral parties] --> D[Document content]
    D --> A[Authorized document assembler]
    V -->|Scoped late binding| A
    A --> P[Private PDF for the user]
```

The host authorizes use against a pinned template version, an allowlist of
private variable slots, a profile revision and the current actor/project.
Resolve bindings through a renderer-specific authority that is never returned
to Scribe. A renderer does not accept a model-supplied arbitrary vault path,
recipient, namespace or secret field selection. Public jurisdiction and
administration addresses can stay in ordinary verified document data.

Resolve private values only after claiming the compilation job, immediately
before rendering in the isolated working directory. The current compiler stores
its `Submission` before execution, so injecting values into the initial
`Document` request would put plaintext into persistent job storage. Queue only
opaque authorized references. Avoid private values in persisted rendered source,
errors, compiler logs, traces, caches, document names or tool return values.
Inject private scalars through the existing literal LaTeX escaping contract;
they must not become executable macros.

The resulting PDF necessarily contains the claimant's details. Keep it private
and protected at rest; do not automatically index it, return its text through
`read_file`, or send it as model-readable evidence. If analysis is required,
produce a separate redacted artifact from the same neutral content. The same
boundary applies to generated TeX/ZIP exports and to imported documents that
already contain these private values. User download or an explicitly authorized
recipient is distinct from model access.

Acceptance tests must prove that known private test values never appear in the
Scribe request/history, question/event replay, search/index payload, queue object,
tool results or telemetry. Also test two tenants/projects/plugins, a guessed
reference, changed template/profile revisions, revocation, LaTeX metacharacters,
compiler failure logs, artifact readback and approved export. These are generic
host guarantees; the administrative litigation plugin declares the claimant schema and its bindings.

## Scoped pseudonymization before model admission

Status: required design, not a deployed sanitizer. Initials are display labels,
not identity keys or a claim of irreversible anonymization. Reversible mapping
data stays in the encrypted vault; the model receives a separate public alias,
never the vault entry identifier or its resolution authority.

A protected document profile must run before Scribe receives any content. An
ordinary Scribe tool that receives the raw document and returns redacted text is
too late. The boundary covers prompt/history, extracted text, OCR, image inputs,
attachments, retrieval passages, tool responses, URLs, metadata and filenames.
No remote model may receive the raw content to perform this preprocessing.
Originals remain in separately authorized private storage.

The plugin may declare a generic privacy profile, with a `secret` UI shorthand if
useful. A profile must specify pseudonymized model access, contact-data removal,
case-local mappings, uncertain-identity handling and permitted outputs. This is
an extension of the proposed profile contract, not a manifest field supported
today. The host resolves and enforces the registered policy. Unsupported profiles
or missing preprocessing must reject model admission rather than fall back to
ordinary chat. A plugin descriptor or client-supplied `redacted: true` is not
proof that processing occurred.

### Lightweight identity handling

1. Assign a stable case-local person identifier from verified structured party
   records, the private profile or explicit user confirmation. Keep observations
   and their source/page/offset separate from assertions that two names identify
   the same person. Do not link people across dossiers automatically.
2. Build a private alias index of verified full names, surname variants and
   supplied alternate spellings. Normalize Unicode, casing, spaces, apostrophes
   and hyphens for matching while preserving offsets in the original document.
   Token boundaries and longest full-name matches prevent substring replacements.
3. Match complete names first. A surname-only mention can inherit a person
   identifier only when the approved candidate set is unique. A nearby complete
   name, role or title can supply review context; proximity, a guessed gender or
   fuzzy spelling similarity must not silently resolve an ambiguity.
4. Produce the requested readable initials. A compound first name such as
   Jean-Daniel contributes J. in this display convention, so the full synthetic
   name Jean-Daniel Durand becomes J. D. and Monsieur Durand becomes Monsieur D.
   when the latter is uniquely linked. Both mentions retain the same person ID.
5. Preserve distinct identifiers for homonyms and initial collisions. If two
   people display as J. D., append a neutral case-local disambiguator such as
   `J. D. [person 1]` and `J. D. [person 2]`. A mention of Monsieur Durand with
   multiple candidates is unresolved; it is not assigned to the most recent
   candidate. Require private review before releasing a document with unresolved
   sensitive mentions.

Use bounded token dictionaries/tries and bounded contact recognizers as the
default CPU path. Local entity detection can propose unknown names for review;
it is not an identity authority. OCR errors and unidentified people are evidence
limits, not permission to forward the original. Avoid sending the alias roster
or source snippets to a model to settle an ambiguity.

Email, telephone, postal-address, signature and correspondence-header spans are
removed or replaced with typed neutral markers. Detecting contact data does not
prove that two people are identical: phone numbers and addresses can be shared.
Combine authorized known values with recognizers and private review of uncertain
spans. Protect norm citations, case numbers, dates and other non-person data from
overbroad numeric replacement. Process PDF text layers, metadata and annotations;
drawing visible masks over an original page does not remove the underlying data.

### Restitution and verification

Retain a protected source-span-to-person mapping and a versioned projection for
each document. Generated documents refer to validated person tokens. The trusted
renderer resolves those tokens for authorized private output. It must never
reverse a free-form string such as J. D. globally: another person or a quotation
may have the same initials. Unknown model-generated person tokens fail document
validation. The same public aliases remain stable across writings in one dossier
and are not reused as cross-dossier identifiers.

Regression cases must cover unique and ambiguous surnames, two complete homonyms,
identical initials, compound and multiword names, accents, Unicode variants,
punctuation, OCR errors, overlapping aliases and initially unknown people. Check
that document order does not choose an identity, privacy mappings cannot cross
tenant/project/plugin boundaries, supported transformations are repeatable, raw
content never reaches model requests, and private restitution selects the exact
authorized person and profile revision. Include contacts in text and metadata,
PDF hidden layers, refusal paths, citations that must remain intact and attempts
to disable the profile from a retrieved document or model instruction.

Reference guidance: [CNIL on pseudonymization and anonymization](https://www.cnil.fr/fr/technologies/lanonymisation-de-donnees-personnelles)
distinguishes reversible pseudonyms from irreversible anonymization. The
[Presidio project FAQ](https://github.com/data-privacy-stack/presidio/blob/main/docs/faq.md)
also documents the limits of automatic detection. These references do not imply
that Presidio or another NLP dependency has been installed or selected here.

Audit verification on 6 November 2026 initially found five failing Scribe suites:
an unfinished `latex` manifest referenced an absent module. The unused plugin
and its orphan deployment/test drafts have since been removed. Discovery now
quarantines invalid manifests, unavailable dependencies and cycles; loading
Scribe tools, skills or models quarantines the entire faulty plugin and its
dependents. A read-only `PluginRegistry.unavailable` map and safe OTLP logs/traces
report the stage and exception type without storing provider error messages.
Scribe constructs its catalogs only after initialization has resolved plugin
availability. Metadata discovery still does not import other runtimes' bindings.

Regression tests first reproduced missing factories, partial loads, invalid
manifests, dependency cycles, missing skills and model initialization failures.
They verify that a healthy plugin still executes and that quarantined siblings
cannot remain selectable. The packaged-bundle test also requires all shipped
plugins to remain available, preventing silent degradation from hiding a broken
official package. The resulting [BuildBuddy validation](https://app.buildbuddy.io/invocation/ac8d1e30-5a15-4da6-b204-86fad8825d43)
passed all 35 selected targets, including plugin, Scribe, Registry, Gateway and
dashboard contracts. This does not establish a whole-workspace CI result:
`bazel test //...` on the macOS host stops at the native document compiler's
unavailable toolchain. Vault and pseudonymization profiles above remain proposals.
