# Galadril MCP

The public MCP at https://mcp.gravitalia.com/ serves Galadril tools through the
existing Envoy and Cloudflare Tunnel. The service also accepts legacy resource
URLs and generation grants scoped to native Pengolo tools.

## Law ChatGPT plugin package

The optional Law distribution builds an archive that links the hosted Galadril
app and bundles the icon and five Skills, including adapted LibreJustice
procedures and references.
Build it from the repository root.

```sh
uv run --package galadril-plugin-law --extra client python -m galadril_plugins.law.package_plugin /tmp/galadril-chatgpt.zip
```

To test the MCP tools in ChatGPT Web, use **Plugins → Add custom MCP server**
with `https://mcp.gravitalia.com/` and OAuth, then install the resulting
connection and select it in a new Work chat. Register the exact callback
displayed for that connection under the Galadril OAuth client. The callback
can differ between connections. See the
[OpenAI Web quickstart](https://developers.openai.com/plugins/quickstart).

To link a different hosted Galadril app in ChatGPT, pass that connection's app ID. Both the `asdk_app_…` ID and the
`plugin_asdk_app_…` form copied from the ChatGPT URL are accepted.

```sh
uv run --package galadril-plugin-law --extra client python -m galadril_plugins.law.package_plugin \
  /tmp/galadril-chatgpt-linked.zip --chatgpt-app-id "$GALADRIL_CHATGPT_APP_ID"
```

The linked archive includes `.app.json`, both plugin manifests and both
MCP manifests. Both plugin manifests reference the hosted app and both MCP
manifests describe the same OAuth resource. Import it into a ChatGPT
workspace with access to the referenced app, check that the plugin shows
both the app and the skills, then invoke a read-only tool in a new chat.

For public distribution, build with `--portable`, upload the portable ZIP
in the [submission portal](https://developers.openai.com/plugins/deploy/submission)
using **With MCP**, and complete MCP connection and review there.

The server supports MCP `2026-07-28` through `server/discover` and
`2025-11-25` through `initialize`. Modern clients discover the Skills extension,
then use `skills/list` and `skills/get` to get the manifest and SHA-256 for each
file. Resource-aware clients can also use `resources/list` and `resources/read`
at `skill://` URIs. Hosts with plugin skills can use the bundled files directly.
MCP discovery and tool calls require a bearer token. The HTTP OAuth challenge
starts the initial connection. If a verified caller lacks a tool scope, the
tool returns an OAuth challenge in `mcp/www_authenticate` so ChatGPT can
request additional consent.

## Workspace tools

Workspace MCP exposes authorized data search, template discovery and
management, LaTeX compilation and job publication. A separate Law deployment
adds legal search. Tool
arguments have bounded schemas. Gateway derives the actor and tenant from
verified identity, then checks current IAM for every operation. An OAuth scope
places an additional restriction on the existing IAM grant.

| Scope | Operations |
| --- | --- |
| `workspace:use` | Required for this MCP resource |
| `legal:read` | Search public law and verify citations when the Law provider is deployed |
| `documents:read` | Read permitted templates and request a document signature review |
| `documents:write` | Manage templates, compile and publish artifacts |
| `data:read` | Permission-filtered indexed data search and model-authorized plugin references |

Configure an operator-owned OAuth client named
`galadril-mcp-chatgpt` in `AUTH_MCP_CLIENTS`, using the exact callback shown by
ChatGPT, the resource URL including its trailing slash, and `workspace:use` plus
the desired tool scopes. Enter the client ID manually and use PKCE S256 with
token endpoint authentication method `none`. Where the corresponding namespaces
are deployed, use their registered client and resource URL for `/law/mcp` or
`/workspace/mcp`.

Set `MCP_PUBLIC_ORIGIN` to the public HTTPS origin, for example
`https://mcp.example:8443`. Set each resource path in `MCP_NAMESPACES`.
Startup rejects a path prefix on the origin so OAuth audiences and the MCP
router use the same path.

### Plugin references and associative search

Call `plugin_references` with a `selection` object containing `capability_id`,
`version`, `revision` (activation UUID), `workspace_id` and `instance_id`
(root UUID). The authenticated tenant and owner come from Gateway. Each call
requires `workspace:use`, `data:read`, the current approved installation and
live model admission of the root, relationships and endpoints. The result
contains `version: 1` and `references`, each limited to instance ID, revision,
symbol and kind. Never treat a reference as permission for a later operation.

Pengolo can bind a single model run through `sendPengolo` with
`temporary: true` and the same coordinates in `pluginContext`, using GraphQL
camelCase field names. Start a fresh chat without project, history, team, web
search, attachments or Library access. The binding is fixed before generation.
Scribe exposes `related_instances(query)` only for this run. The ranker reloads
the admitted topology and tenant-approved embedding profile from Gateway
before embedding, before graph traversal and before releasing suggestions.
The host-only `plugin_context` response contains `context` and
`embedding_profile`. Gateway resolves the profile through Registry on every
request. Both encoder roles must support text in a v1 cosine space with 1024
dimensions. Among compatible profiles the first space ID in lexical order
wins. An unavailable or incompatible profile prevents ranking. Public
and delegated MCP callers cannot request the host response. The
`plugin_references` operation does not use or disclose the profile.
Values, documents and assertions stay outside the graph.
The model receives ranked references
tagged `gol_association`. A suggestion cannot commit a change.

The temporary generation pins a digest of the authorized topology, instance
revisions and exact embedding profile. Gateway checks it on output delivery
and transcript reads. A changed graph, changed profile or revoked release
invalidates the run. These conversations cannot be continued or restored from
a Scribe checkpoint.

### Compiling documents

Discover a template and read its entrypoint, CLS and included TeX before writing.
Use the same `project_id` throughout discovery, compilation and job polling. Use
a stable UUID `idempotency_key` for each compilation. For a vault-bound template,
check readiness with `document_case_status` and pass the requested body in
`document.source`. Poll `document_job_status`, then save with `document_job`.

External compiler executions are bound to tenant, user, OAuth client and project;
they do not create artificial Pengolo generations. Native generations reuse the
same compiler authorization and publication logic. Private profile fields remain
in the encrypted vault and are bound only through the trusted compiler callback.
Published files retain the existing IAM, checksum checks and retention policy.

Publication returns both `resource_link` and a textual HTTPS download URL. The
URL requires a Galadril browser session and current file access. Raw object-store
keys, credentials and PDF bytes are not included in model results.
If the MCP download origin is unavailable, the response retains the saved file's
metadata and reports that it cannot provide a download link.

## Pengolo transport

The shipped Compose configuration sets `SCRIBE_WORKSPACE_MCP_URL`. Workspace
operations then go through this MCP, including templates, compilation,
retrieval and public Web search. Local UI adapters retain question cards and
progress events. Execution checkpoints and conversation memory remain on their
internal control channel. An MCP error never triggers a second native execution
of a potentially mutating operation.

Gateway exchanges the generation capability for a short-lived resource-bound
grant. The parent capability stays inside Gateway. The internal adapter is hidden
from the public tool catalogue. Gateway rechecks the generation, project and
specialized-context restrictions before forwarding each native operation.

## Federated legal search

The optional Law provider queries Légifrance and LibreJustice concurrently. It
returns up to five hits in each provider’s ranking and skips cross-provider
duplicates identified by official document ID. LibreJustice uses its reranker
for decisions and the requested version date for dated normative searches.
Enable the separately built Law MCP image with
`infrastructure/docker/law-provider.yaml` and its operator-owned MCP namespace
configuration. The development CLI action `mcp-keys` can add the LibreJustice
and PISTE keys. For LibreJustice configuration, the Law provider accepts
`LIBREJUSTICE_API_KEY_FILE` to a mounted private file or supply
`LIBREJUSTICE_API_KEY` through the service environment. Send only public legal
search terms to these services.

Use `search_decisions` for reproducible LibreJustice passes. Its `request`
supports `solution`, `seat`, `formation`, `publication`, `legal_domain`,
`legal_instrument`, `legal_article`, `search_in`, date bounds, mode and sort.
The response retains the upstream facets, pinned hits and reported total.
`get_decision` reads the complete response, including the appeal chronology
when present. `search_norms` and `get_norm` accept `as_of` and preserve the
provider's source and version information. Use `fetch` and `verify_citation`
to check French decisions against Légifrance and use the dated official funds
to establish the applicable French norm. Consult the official publisher for
other legal orders. Oversized responses require another authorized source for
the complete document.

Each provider can be unavailable independently. The citation verifier always
re-fetches from Légifrance and never uses LibreJustice or Judilibre as proof.

### Optional PISTE credentials

When Law is enabled, `/law/mcp` can remain registered without PISTE credentials so previously
connected clients can recover gracefully. Missing, invalid or unavailable
credentials produce a normal `status: unavailable` tool result, with no verified
source or citation. Other tools and agent iterations remain available.

Use `infrastructure/docker/law-mcp.yaml` after the Law provider overlay to
mount the PISTE credential files read-only. Enable the separate
`infrastructure/docker/law-scribe.yaml` overlay when Scribe must load the
reviewed Law implementation for local Skills, profiles or templates.
Credentials are loaded lazily, outside discovery. After an initially missing
configuration becomes available, a subsequent call can activate the provider.
PISTE errors never include credential details in the tool result.

## Validation

Run the fixture scenario and regression suites on BuildBuddy.

```sh
bazel test //services/mcp/tests:workspace_test //plugins/tests:law_mcp_test \
  //plugins/tests:mcp_auth_test //plugins/tests:document_templates_test \
  //plugins/tests:piste_test //plugins/tests:law_instruction_test
```

The scenario starts with opposing `solution` filters, reads a decision and a
historical norm, verifies the citation against an official-source fixture,
then reads the `recoursadmin` template target, submits LaTeX, polls the
compilation and receives a session-protected PDF link. LibreJustice, PISTE and
Gateway are fixture boundaries. The scenario exercises the actual MCP tools
and wire contracts.

## Protocol integration boundaries

The workflow package describes tool usage for both ChatGPT and Galadril clients.
The same Markdown sources and references are served as MCP resources. Skill
installation and MCP resource discovery do not grant access to workspace data.

| Convention | Integration and verification |
| --- | --- |
| SEP-414 | The native MCP client places W3C trace context in request metadata. Workspace operations continue that trace into Gateway over HTTP. Baggage stays at the incoming boundary. |
| SEP-986, SEP-1303, SEP-1613 | Keep existing tool names and typed request schemas stable. Invalid arguments must return a tool error before Gateway is invoked. |
| SEP-1024 | Applies to installing locally executable MCP servers on the client. This plugin connects to a remote HTTPS endpoint. |
| SEP-1577 | Galadril research uses its own model runtime. |
| SEP-1686, SEP-2663 | Compilation has durable job handles through `compile_document` and `document_job`. The standard Tasks extension and durable legal research through the external MCP catalogue remain pending. |
| SEP-1865 | `document_job_status` has a read-only, network-free MCP App. The same tool returns text and structured data to clients without App support. |
| SEP-2640 | The modern Skills catalogue lists the shipped files with digests. |
| MCP Events | Subscriptions, webhook delivery and scheduled legal monitoring remain pending. |

The `mcp.librejustice.request` trace records provider operation, HTTP status
and outcome. The `galadril.mcp.librejustice.duration` OTLP histogram records
seconds by operation and outcome. Queries, source addresses and credentials
stay out of those dimensions.
