# Galadril Plugin API

Galadril hosts versioned extension contracts. A plugin owns its domain
schemas, ontology, algorithms, connectors, tools and specialized runtime.
The host owns capability resolution, authorization, orchestration and effect
settlement. Installing a compatible plugin must leave the host binaries
unchanged.

## Publication and activation

A manifest declares what an extension provides and the API versions it
supports. The operator catalogue identifies the approved executable artifact
by digest. Registry validates both contracts and binds an immutable pipeline
revision to the exact capability, version, artifact and approved projections.
The runtime checks the artifact actually selected for execution. A digest of
the pipeline definition identifies the workflow and cannot authenticate the
executable. Tenant activation and the current authorization policy determine
whether a new invocation can start.

Deactivation removes a capability from available inventory and denies new
invocations. Historical pipeline revisions, ontology generations, provenance
and signed receipts keep their identities. A worker must obtain current
authorization for each new effect, including during replay. Settlement of an
already accepted effect follows its original permit, fence and termination
rules.

The [Registry v1 protobuf](../../../schemas/registry/v1/registry.proto) defines
`ListExecutableCapabilities`, `ResolveExecutableCapability` and
`SetExecutableCapabilityActivation`. The first executable release binding is
`AlgorithmProposalBinding`, which carries the artifact digest, projection
version, input path and output key. The author selects a capability ID and
version. Registry records the operator-approved binding in the revision.

Registry requires the authenticated Gateway source for inventory and mutation.
Gateway derives the tenant and actor from the authorized request. Activation
changes compare the expected activation revision. Revoked records retain an
activation revision for conflict checks. Reactivation produces a fresh
revision, and new effects must use the epoch that authorized their invocation.
Registry currently loads the approved operator catalogue from a read-only mount
at startup. Adding an approved release requires restarting Registry with the
updated catalogue. Activation and revocation update tenant state without
rebuilding or restarting the host. A published revision retains the approved
release binding for historical access under the existing policy.

## Extension contracts

| Extension | Host boundary |
| --- | --- |
| GOL ontologies, types, relations and constraints | Registry installs a scoped draft, compiles dependencies and publishes the immutable generation. Gateway authorizes installation and access. |
| Pipeline definitions, blocks and transformations | Registry compiles exact bindings. Pipeline, Studio and GraphQL discover the published capability and its parameter and result schemas. A plugin receives only the data and parameters projected for that invocation. |
| Collection, events and schemas | A connector presents authorized ingestion provenance. Intake verifies the published source contract and uses the appropriate versioned Avro or schema binding before routing. |
| Retrieval, search and resource resolution | The host authorizes the operation and sends the minimal query to the approved service. Returned references carry provenance and undergo authorization at subsequent use. |
| Scientific runtime and inference | Vision selects an approved artifact and dispatches through the existing Local or Ray contract. Workloads retain their resource quotas and reservations until execution or retirement is confirmed. |
| Sink and external effect | Vision owns sequencing and fence checks. Gateway authorizes the exact action and destination, issues a scoped permit, and verifies its settlement. A plugin may propose an effect. |
| MCP tools and Pengolo | Discovery projects the currently authorized tools and schemas. The tool host resolves the immutable capability and validates inputs before invocation under the live policy. |
| GraphQL and Studio extensions | The host serves typed catalogue entries and approved UI descriptors. Credentials, tenant policy and GraphQL authorization stay with the host. |

Use the existing Registry gRPC and Protobuf conventions, GOL capabilities,
Avro contracts, the worker protocol and the existing GraphQL and MCP
surfaces. Keep transport-specific details in adapters. The same catalogue
entry must resolve consistently across discovery, publication and runtime.
Treat an unsupported capability version as an explicit resolution error.

## Studio extensions

A plugin declares an optional `frontend` map in its manifest, keyed by
capability ID. Registry stores the version 1 descriptor on the corresponding
release approval and includes it in the release digest. An update that changes
the descriptor requires a new release. Registry exposes the descriptor to
Gateway only while the matching tenant activation is current.

Studio validates the versioned schema and renders it with the platform's Vue
components. The contribution consists of data. The contract rejects unknown
fields, JavaScript, TypeScript, WebAssembly, HTML, custom CSS, templates, event
handlers, executable modules and external content. This applies to every
publisher, including Galadril. Studio owns navigation and rendering.

| Field | Contract |
| --- | --- |
| `version` | Descriptor API version. Use `1`. |
| `entries` | Bounded list of entries with local `id`, `kind` and `title`. Optional properties declare text, host layout and icon, bound children, steps, typed fields, a route and registered actions. |
| `actions` | Explicit operation names the host can send to the approved extension service. |
| `permission` | Live tenant permission required for disclosure and invocation. Use `view`, `ingest` or `manage`. |
| `business_context` | Optional, versioned limits on the published GOL symbols, document links and vault slots available to this release. |
| `analytics` | Optional analytical templates with unbound source projections, dimensions, measures and host visualization kinds. |

Entry kinds cover pages, settings, navigation, widgets, modals, resources,
actions, selectors, parameter editors, forms and components. The descriptor
is limited to 64 KiB. The host resolves
routes in the extension namespace and permits settings entries at
`/settings/<id>`. Protected routes and reserved identifiers are unavailable.
An entry can describe a stack, grid, tabs, accordion, drawer, wizard, table,
list or cards. Child references stay in the same descriptor and are bounded
to keep the rendered tree finite. Each contribution carries host-generated
publisher attribution.

Input fields can describe text, paragraphs, email addresses, hosts,
passwords, numbers, integers, booleans, choices and authorized resource
selectors. Properties such as bounds, conditional visibility, grouping and
wizard steps come from the schema. Table rows supply only declared fields
to a detail view. Initial loads use the approved action on an authorized
mounted view. Wizard transitions and form submissions invoke only registered
actions, and a password uses a host-controlled credential prompt.

Use the SDK to validate the manifest before preparing an approval. The runtime
can output the normalized descriptor for one capability.

```sh
uv run --package galadril-plugin-runtime galadril-plugin-frontend MANIFEST CAPABILITY_ID
```

A declarative settings entry may use a descriptor like this one.

```json
{
  "version": 1,
  "entries": [
    {
      "id": "observations",
      "kind": "settings",
      "title": "Observations",
      "route": "/settings/observations",
      "description": "Review this source's collection settings."
    }
  ],
  "actions": [],
  "permission": "view"
}
```

Gateway's `extensionUi` query returns capability ID, version, activation
revision and frontend descriptor for the current authorized actor.
`extensionOperation` requires the exact capability, version and activation
revision. Gateway rechecks the approved operation name, the tenant permission
and the available service binding before forwarding the authenticated actor.
The gateway routes a call through the operator's configured bridge for that
tenant and exact release. The service validates submitted values and enforces
contextual resource rights. Secrets stay out of descriptors, URLs, telemetry
and cached state. A tenant,
actor or activation change drops mounted extensions, pending requests and
their state. Revocation prevents new invocations even before the client
refreshes the catalogue.

### Declaring analytical templates

Set `frontend[capability_id].analytics` on an owned release. A contribution
with only analytical templates uses empty `entries` and `actions`. The plugin
SDK exports `FrontendAnalytics`, `AnalyticalDashboard` and
`DashboardTemplate`. The following complete descriptor declares a mean per
region over a property projected from authorized events.

```json
{
    "version":1,"permission":"view","actions":[],"entries":[],
    "analytics":{"visualizations":["chart"],"dashboards":[{
        "id":"analysis",
        "definition":{
            "version":1,"title":"Readings",
            "sources":[{"id":"obs","label":"Events","grain":"observation",
                "input":{"kind":"events","fields":["region","reading"]}}],
            "fields":[{"id":"region","label":"Region","source":"obs","kind":"text"},
                      {"id":"reading","label":"Reading","source":"obs","kind":"decimal","unit":"m"}],
            "measures":[{"id":"avg","source":"obs","label":"Mean","field":"reading","op":"mean","unit":"m"}],
            "widgets":[{"id":"by_region","title":"By region","kind":"chart","rows":["region"],"columns":[],"measures":["avg"]}]
        }
    }]}
}
```

Declare one to eight dashboards with distinct local frontend IDs. List the
required host renderers once in `visualizations`. Supported kinds are
`pivot`, `chart`, `map`, `graph`, `table`, `slicer` and `metric`. All
widgets reference local field and measure IDs. Each source supplies a grain,
a kind from `events`, `history`, `instances`, `pipeline` or `causal`, and
one to 32 projected field names. Use `alias=property` to rename a field.
Use `fields` as dimensions, optional `hierarchies` for drill paths and
`relations` for declared cross-source joins. Measures support `count`,
`distinct`, `sum`, `mean`, `ratio`, `min`, `max` and `median`. A ratio
uses two numeric fields of the same unit within one source.

The approval digest covers the complete descriptor. Registry validates
the template before approval. Gateway projects it through `extensionUi`
only for an active release and a permitted actor. Studio binds the
source coordinates separately before requesting `analyticalSnapshot`.
The template cannot provide IDs for stored records, installation pins,
time windows, saved selections or executable rendering logic. Each
snapshot requires fresh source authorization, including requests carrying
a known snapshot hash.

### Declaring a business context

Set `frontend[capability_id].business_context` on an owned capability. The SDK
exports `BusinessContext` and `VaultRequirement` for authors who construct a
manifest in Python. The following JSON is the value of `business_context`.

```json
{
  "version": 1,
  "ontology_id": "fixture.assets",
  "roots": ["Asset", "Location"],
  "relations": ["Assignment"],
  "documents": true,
  "max_nodes": 12,
  "vault": [
    {
      "slot": "annotation",
      "kind": "private",
      "purposes": ["create", "update", "human_read"],
      "retention_days": 7
    }
  ]
}
```

The manifest must package exactly one ontology with that ID. Use a qualified
lowercase module name of at most 128 characters. Declare 1–64 root entities
and up to 64 traversable relations by case-sensitive local GOL name. Each
name can appear once across both lists and is limited to 128 characters.
`documents` is a required boolean. The required `max_nodes` bounds one
projection to 1–64 nodes. Both `relations` and `vault` default to empty lists.

Declare up to 32 slots with distinct frontend identifiers. Each requires a
kind (`secret`, `credential`, `private` or `restricted`) and a nonempty list of
distinct [vault purposes](plugin-vault.md). Retention ranges from 1 to 365
days and defaults to 30. Include only metadata. A reserved purpose has no
effect until the host provides an authorized implementation.

Registry includes the normalized declaration in the release digest. Changing
a purpose, traversal limit or other effective setting invalidates the old
activation. Omitting the context preserves existing descriptor fingerprints.
The host resolves the exact published generation and checks live
[instance authorization](gol-instance-authorization.md) for each operation.
An approved descriptor cannot grant access to data or provision a resource.

## Plugin marketplace

The marketplace lists releases through `pluginMarketplace` for current
authorized members. It reads operator-reviewed Registry metadata on exact
releases. The query requires no worker invocation. Availability, active
installation and disabled state come from Registry. Configuration required is
a declaration for the UI, independent of activation. Manage permissions come
from Gateway's live checks and constrain the activation control.

The optional `marketplace` approval object records the name, publisher,
description and operator-assigned origin (`official`, `third_party` or
`community`). It can include compatibility, license, feature and requirement
lists, permission and data categories, destinations, configuration requirements,
readme and changelog text, and digest-pinned PNG illustrations. Studio renders
metadata as text and host components. The metadata is limited to 64 KiB.
Illustrations are supplied inline as canonical base64 PNGs, each limited to
32 KiB decoded and 768 pixels per side. Registry validates their format,
dimensions and digest before disclosure. Marketplace declarations explain what the service requests.
They never grant permissions or authorize destinations.

### Installation, lifecycle and resource configuration

Studio separates **Available plugins** and **Installed plugins**. Both views
support sorting by name, publisher or category. Changing between tiles and
rows preserves the order. The release page shows its documentation, requested
access, versions, existing installations and any declared inputs, outputs,
dependencies and changes.

1. **Prepare an installation.** Select an approved version. A simple release
   opens a permission review. A configurable release can collect typed
   settings and check exact dependencies first. The review shows proposed
   values, requested access, data categories, destinations and declared
   outputs. Outputs describe the expected result. The preview never executes
   a plugin to predict its output. Save an incomplete draft to resume it in
   this catalog session. Drafts exist in page memory only. Navigating away,
   losing management access, changing identity, changing the activation
   revision or reloading the document discards affected drafts.
2. **Administer the installation.** Use **Edit installation** to replace
   non-secret parameters for the same version. Select another approved
   version to review an update. Studio passes the old version and its
   activation revision together, so Registry can retire it and activate
   the replacement in one tenant revision. An unchanged configuration keeps
   the current revision. A changed configuration invalidates old handles.
   Deactivation blocks new invocations and preserves history.
3. **Configure resources.** The **Configuration** link appears only for an
   active version for which Gateway disclosed an authorized settings entry.
   The command palette searches those entries by title or capability ID.
   These shortcuts stay out of query history. Personal preferences do not
   host plugin panels. A settings route is a deep link into this catalog.
   Studio keeps the selected release and entry when clearing provider
   callback parameters. Credentials belong in protected resource flows,
   never in installation settings or drafts.

The optional `marketplace.installation` object is part of the approval digest.
Each array holds at most 16 elements. At least one array must be nonempty.
An example for a neutral reporting plugin follows.

```json
{
  "version": 1,
  "inputs": [
    {"id": "batch", "label": "Batch size", "type": "integer", "required": true, "min": 1, "max": 50},
    {"id": "mode", "label": "Mode", "type": "select", "required": true, "options": ["Daily", "Hourly"]},
    {"id": "diagnostics", "label": "Record diagnostics", "type": "boolean", "required": false}
  ],
  "dependencies": [{"capabilityId": "weather.input.station", "version": "1.0.0"}],
  "outputs": ["Observation report"]
}
```

Integers have explicit bounds within ±1,000,000. Selectors contain 2–16
distinct choices. Plain text is capped at 128 UTF-8 bytes. Optional values
are omitted. Undeclared fields, invalid types, missing required values and
unavailable dependencies block activation. A required plugin is never
installed or granted permissions implicitly.

Gateway uses `administration.setExecutableCapabilityActivation` with
`expectedReleaseSha256` for the reviewed release, `expectedActivationRevision`
for an existing installation, and `installationJson` for the full input
object. A replacement adds `replacesVersion` and `replacesRevision`.
Use `resumeInstallation: true` to restore a retained installation after
deactivation. See [installation identity](plugin-installation.md) for
recovery, upgrades and fresh installation isolation.
Registry validates values against the approved schema and pins dependency
revisions. Losing a dependency invalidates dependent operations. An operator
must review the updated dependencies before reactivation. Only managers
receive saved parameters through the catalog. An operator-configured
private service binding must opt in with `installation_protocol: 1` to
consume nonempty parameters. The authenticated Gateway sends those values
in the sensitive `x-extension-installation` header as unpadded base64url JSON.
Workers must authenticate the bridge before reading that header and exclude
it from logs. Encoding provides no confidentiality.

Gateway requires every action to appear both in the approved frontend
descriptor and in the operator's `allowed_actions` service binding. Automatic
panel and option reads additionally require `read_actions`. The host reserves
`consent_providers`, `consent_begin` and `consent_complete` for an
operator-configured OAuth client. A declaration cannot use them in a field,
wizard or action. Without matching operator pins, no provider redirect starts.

## Importing a package for review

Use **Import a plugin** in the catalog to submit a third-party ZIP. The
`canImportPlugin` query reflects the caller's current tenant management
permission. Gateway checks it again for `importPluginArchive`. The mutation
accepts one base64 string, never a caller-selected tenant or approval flag.
The ZIP contains a root `plugin.json` and passive resources such as GOL
sources, JSON descriptors and Avro schemas. Keep the ZIP below 512 KiB,
with at most 64 entries, 512 KiB per file, 2 MiB expanded and a maximum
expansion ratio of 64 to one. Store files directly or use deflate. Paths
must be relative and unambiguous. Never include credentials.

Registry validates the package without executing or installing it. A
successful submission returns the plugin ID, version and SHA-256 of the
submitted bytes. Studio checks this digest before displaying the receipt.
Registry admits at most four concurrent uploads per process and retains
at most sixteen distinct immutable submissions per tenant.
The catalog displays pending receipts separately from installable
releases. Gateway checks management authority for `pendingPluginArchives`
and exposes only the current tenant's plugin IDs, versions and digests.
This list has no action, files, release metadata or executable bindings.
It survives a reload. A matching approved listing replaces the receipt
in the catalog without activating the plugin.
An operator still reviews the contents, builds or identifies any backend
artifacts through the normal supply chain, and approves a release before
it can be activated. The upload path never places any file in a runtime's
distribution directory, import path or public storage.

The [OWASP file upload guidance](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html)
highlights the risks of general-purpose ZIPs. Registry accepts a restricted
data package. It reads bounded streams in memory without extracting paths
to disk. It compares central and local headers, checks the complete byte
layout and rejects ambiguous names, colliding ancestors, links, executable
permissions and unsupported content. Compressed bytes, expansion ratio,
entry count and expanded sizes have independent limits. A valid digest
identifies the submitted bytes and grants no trust.

### Distribution scope

The Registry operator controls distribution in the executable release
catalog. A registered official listing without a tenant archive is available
to authorized members of every tenant. Its activation, configuration and
user permissions remain local to each tenant.

For a reviewed ZIP, set the approval's `tenant_archive` beside
`capability_id` and `capability_version`. Supply the uploading tenant's ID
and the SHA-256 from its immutable receipt. For example, an approval for
the tenant `research` has the following shape, with the example digest
replaced by the receipt digest.

```json
{
  "tenant_archive": {
    "tenant_id": "research",
    "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }
}
```

Registry requires this scope for community and third-party listings.
Global and legacy capabilities reserve their entire plugin namespace,
including other versions. Registry rejects a private approval claiming
official status and rejects replacement bytes for an existing tenant,
plugin and version. Exact replays are idempotent.
It verifies the local receipt, version and
declared capability before listing, resolving or activating the release.
The tenant and archive digest are included in the release fingerprint.
Even importing identical bytes into another tenant cannot transfer an
approval. Publishing a global release requires a separate operator decision.
The upload API accepts no ownership, visibility or trust fields.

## Effects and isolation

Some operations require an object related to the admitted source. A plugin
can interpret its own schema and propose a relation or selector. Gateway
establishes trusted provenance for the primary and secondary objects and
checks their versions, digests and tenant before the operation. Gateway
chooses the approved destination and issues a single-use grant. A receiver
such as Scribe sees the authorized bytes through a bounded transfer and
returns terminal evidence for the exact request. An uncertain outcome keeps
its authorization and resource holds under the original policy.

An isolated invocation receives its projected inputs and has no access to the
host's service credentials, arbitrary internal endpoints or tenant storage.
Registry chooses approved runtime bindings. The operator owns workload
identity and isolation. The plugin's self-reported identity cannot establish
its artifact or grant privileges.

## Design references

Studio adapts the input review and draft workflow from
[Foundry Marketplace installation](https://www.palantir.com/docs/foundry/marketplace/install-product)
and the version review from
[Marketplace upgrades](https://www.palantir.com/docs/foundry/marketplace/upgrades).
The distinction between installation inputs and operational connection
settings follows [Data Connection source setup](https://www.palantir.com/docs/foundry/data-connection/set-up-source).
Studio keeps drafts in memory and uses its existing Galadril UI and Carbon
components throughout these flows.

Kubernetes separates declarative extension schemas and validation from
independently hosted APIs. Galadril uses Registry for the declarative catalogue
and introduces an external service only for a capability that requires one.
[Extending the Kubernetes API](https://kubernetes.io/docs/concepts/extend-kubernetes/api-extension/)

Backstage extension points separate a consumer contract from its implementation.
Galadril uses this separation for discovery and presentation, with deployment
and invocation authorization at the host boundary.
[Backstage backend extension points](https://backstage.io/docs/backend-system/architecture/extension-points/)

The WebAssembly Component Model uses WIT imports and exports to describe host
and component interfaces. It informs explicit dependency and capability
boundaries. The current qualification uses the existing worker and service
runtimes. A new component runtime requires a concrete workload and measured
benefit. [WIT worlds](https://component-model.bytecodealliance.org/design/worlds.html)

## Qualification

- Build and run the kernel without the Utils and Law packages in its dependency
  closure.
- Register a new plugin with its own ontology, pipeline, transformation,
  retrieval service and MCP tool, using only the public contracts.
- Verify that authorized tenants can discover each capability in the relevant
  interfaces and run it under GOL. Reject a foreign tenant, a mismatched
  version, a substituted artifact and a plugin claim of effective privilege.
- Disable the plugin and verify that new discovery and invocations stop.
  Verify that referenced historical revisions and receipts retain their
  identities and access controls.

Current qualification covers Local and plugins. The KubeRay deployment
configuration is deferred to a separate change.

The Local functional test on `76d6cb2f` ran one real Kafka observation through
SigLIP2 2.1.0 INT8 CPU inference, LI-ESKG resolution and PostgreSQL. It checked
positive and negative access through SpiceDB. The resulting 768-dimensional
embedding was finite and normalized.
[Local functional test](https://app.buildbuddy.io/invocation/cf5fb919-0444-4244-861a-0ca79a85652a)

The Signalprobe launcher test ran the standalone plugin executable extracted
from its OCI fixture on Linux. It verified the artifact digest, the sealed
executable on the original child PID, the result of six words and exact process
reaping. Registry activation and MCP transport have separate component proofs.
The composed plugin pipeline, registered retrieval runtime and authorization
through Pengolo require distinct end-to-end proofs.
[Native executable](https://app.buildbuddy.io/invocation/80d84176-0c17-4a63-9059-3e3f9763baf1)
[Registry persistence](https://app.buildbuddy.io/invocation/7a8ed6fc-e5b9-44dc-ab10-6eff5bb0ada9)
[MCP transport](https://app.buildbuddy.io/invocation/d6ca1169-dc55-4580-b293-be2e486c5527)
