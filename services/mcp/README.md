# Galadril MCP

The public MCP at https://mcp.gravitalia.com/ serves Galadril tools through the
existing Envoy and Cloudflare Tunnel. The service also accepts legacy resource
URLs and generation grants scoped to native Pengolo tools.

## ChatGPT client

The [ChatGPT package](../../integrations/chatgpt/README.md) connects to the
hosted Galadril workspace. Its two bundled Skills cover workspace discovery
and LaTeX. Each server deployment advertises its authorized tools and
provider-specific resources separately. Adding a provider leaves the
client archive unchanged.

Build the archive from the repository root.

```sh
uv run --package galadril-chatgpt galadril-chatgpt /tmp/galadril-chatgpt.zip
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
uv run --package galadril-chatgpt galadril-chatgpt \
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
management, LaTeX compilation and job publication. Operators can add
providers to selected OAuth resources. Tool arguments have bounded schemas. Gateway derives the actor and tenant from
verified identity, then checks current IAM for every operation. An OAuth scope
places an additional restriction on the existing IAM grant.

| Scope | Operations |
| --- | --- |
| `workspace:use` | Required for this MCP resource |
| `legal:read` | Search public law and verify citations when the French administrative provider is deployed |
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

### Composing providers

The base [Compose service](../../infrastructure/docker/mcp.yaml) serves
`workspace` alone. Each entry in `MCP_NAMESPACES` binds a path to an OAuth
audience, clients and required scopes. The operator sets `provider` to a
single reference or an ordered list of up to 16 references. Put the optional
`workspace` first. Pin each plugin capability once by exact release version.
The compatibility spelling `workspace+<capability>@<version>` is also
accepted for one added provider.

The [French research overlay](https://github.com/Aeluin-Technologies/plugins/blob/d1119500d0db2c7cb33c297aa92eb5229941c138/plugins/recours_contentieux_administratif/deploy/compose/law-provider.yaml)
uses the single-provider spelling for compatibility. The equivalent root
namespace uses this list.

```json
{
  "provider": [
    "workspace",
    "recours_contentieux_administratif.mcp.research@0.4.0"
  ],
  "capability_id": "core.mcp.workspace",
  "path": "/",
  "scopes": ["workspace:use"],
  "clients": ["galadril-mcp-chatgpt"],
  "request_body_limit": 1048576
}
```

To add another provider, append its pinned capability to that list.
For example, the [composition test](tests/test_multi_provider.py) adds
a synthetic index with its own `index:read` scope. It uses this value
for `provider`.

```json
[
  "workspace",
  "recours_contentieux_administratif.mcp.research@0.4.0",
  "example.mcp.index@1.2.0+build"
]
```

Include each provider and its dependencies in the server image and in
`GALADRIL_PLUGIN_ALLOWLIST`. Obtain client consent for the scopes of each
requested tool. In this example a caller with `workspace:use` can discover
the workspace. A call to `search_decisions` also requires `legal:read`.
LibreJustice is reached through the research provider. The caller cannot
supply an import path, select a provider through tool arguments or reuse a
token issued for a different audience. Duplicate capability IDs or tool
names stop startup. Combined audiences reject delegated Pengolo credentials.
Keep `/workspace/mcp` and `/law/mcp` separate for native calls and clients
with narrower grants.

In Pengolo, select the administrative context and the research capability
explicitly, either directly or through a Skill dependency. General chats
and civil and criminal contexts do not inherit administrative tools.

### Plugin references and associative search

Call `plugin_references` with a `selection` object containing `capability_id`,
`version`, `revision` (activation UUID), `workspace_id` and `instance_id`
(root UUID). Use a bare workspace UUID for personal records or
`project:<uuid>` for an explicitly selected project. Gateway resolves the
authenticated tenant and principal and checks project membership separately.
Each call
requires `workspace:use`, `data:read`, the current approved installation and
live model admission of the root, relationships and endpoints. The result
contains `version: 1` and `references`, each limited to instance ID, revision,
symbol and kind. Never treat a reference as permission for a later operation.

Pengolo can bind a single model run through `sendPengolo` with
`temporary: true` and the same coordinates in `pluginContext`, using GraphQL
camelCase field names. Start a fresh chat without project, history, team, web
search, attachments or Library access. The binding is fixed before generation.
The scoped request excludes ambient personal instructions, project instructions,
specialists and reviewer sharing. For this run Scribe exposes
`current_references()` for exact revision, GOL definition pins and roles, and
`related_instances(query)` for ranked suggestions. Neither tool accepts a new
selector. The ranker reloads
the admitted topology and tenant-approved embedding profile from Gateway
before embedding, before graph traversal and before releasing suggestions.
The host-only `plugin_context` response contains `context` and
`embedding_profile`. Gateway resolves the profile through Registry on every
request. Both encoder roles must support text in a v1 cosine space with 1024
dimensions. Gateway takes the first compatible space in Registry order. An unavailable or incompatible profile prevents ranking. Public
and delegated MCP callers cannot request the host response. The
`plugin_references` operation does not use or disclose the profile.
Values, documents and assertions stay outside the graph.
The model receives ranked references
tagged `gol_association`. A suggestion cannot commit a change.

For a reviewed ESKG conclusion, `pluginContext.facts.deduction` is true.
One selected name must exactly match a release-approved `model_questions`
entry on this root. The same revision, definition and explicit consent
are required. The provider receives only the revision and named status.
The host disables the neighborhood tools and rechecks the authorized answer
on generation access. See [the transfer boundary](../../docs/src/architecture/eskg-v2.md#controlled-model-transfer).

For scalar values the optional `pluginContext.facts` input adds `current_facts()` to this run
only. A user must review the displayed values and send `consent: true`,
`selectedFields` (1 to 16 distinct names), `expectedRevision` and
`expectedDigest` (the displayed GOL definition SHA-256). The request carries
names and pins only. Each name must belong to the approved release's
`business_context.model_fields` list for that root symbol. Only non-secret
booleans and nonempty text up to 1024 UTF-8 bytes are eligible. Plugin
reviewers must exclude sensitive fields. Users should leave any field
containing private material unchecked.

Gateway verifies the generation and repeats GOL transfer checks before
returning just the selected fields, revision and definition digest through
the host-only `plugin_facts` operation. Scribe rejects extra fields, metadata
or different pins. The model cannot select fields, change roots or request
neighbor values, files, vault slots or actor and tenant identities. Treat
any returned text as untrusted evidence and cite the root revision.

The temporary generation pins a digest of the consent, authorized topology, instance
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

The optional French administrative provider queries Légifrance and
LibreJustice concurrently. It returns up to five hits in each provider’s
ranking and skips cross-provider duplicates identified by official document ID. LibreJustice uses its reranker
for decisions and the requested version date for dated normative searches.
Enable the separately built French administrative MCP image with
[law-provider.yaml](https://github.com/Aeluin-Technologies/plugins/blob/d1119500d0db2c7cb33c297aa92eb5229941c138/plugins/recours_contentieux_administratif/deploy/compose/law-provider.yaml) and its operator-owned MCP namespace
configuration. The development CLI action `mcp-keys` can add the LibreJustice
and PISTE keys. For LibreJustice, set
`LIBREJUSTICE_API_KEY_FILE` to a mounted private file or supply
`LIBREJUSTICE_API_KEY` through the service environment. Send only public legal
search terms to these services.

After authentication, use `tools/list` to check availability. A minimal
read-only request on the root resource with `workspace:use` and `legal:read`
looks like this.

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/call",
  "params": {
    "name": "search_decisions",
    "arguments": {
      "request": {
        "query": "vice de procédure",
        "seat": ["FR.CE"],
        "solution": ["REJET"],
        "sort": "date_desc"
      }
    }
  }
}
```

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

With the administrative extension enabled, `/law/mcp` can remain registered
without PISTE credentials so previously connected clients can recover
gracefully. Missing, invalid or unavailable credentials produce a normal `status: unavailable` tool result, with no verified
source or citation. Other tools and agent iterations remain available.

Use [law-mcp.yaml](https://github.com/Aeluin-Technologies/plugins/blob/d1119500d0db2c7cb33c297aa92eb5229941c138/plugins/recours_contentieux_administratif/deploy/compose/law-mcp.yaml) after the provider overlay to mount
the PISTE credential files read-only. Enable the separate
[law-scribe.yaml](https://github.com/Aeluin-Technologies/plugins/blob/d1119500d0db2c7cb33c297aa92eb5229941c138/plugins/recours_contentieux_administratif/deploy/compose/law-scribe.yaml) overlay when Scribe must load the
reviewed Law foundation and `recours_contentieux_administratif` for local
Skills, profiles and templates. The historical URLs, overlay names and
credential variables remain stable for existing clients. The MCP overlay
allows only these two plugins and resolves `recours_contentieux_administratif.mcp.research`.
Law alone publishes no French provider or document template.
Credentials are loaded lazily, outside discovery. After an initially missing
configuration becomes available, a subsequent call can activate the provider.
PISTE errors never include credential details in the tool result.

## Validation

Run the fixture scenario and regression suites on BuildBuddy.

```sh
# In Galadril
bazel test --config=ci //services/mcp/tests:workspace_test //services/mcp/tests:multi_provider_test \
  //plugins/tests:mcp_auth_test //plugins/tests:document_templates_test
# In the independent distributions repository
bazel test --config=ci //:test_law_mcp //:test_piste //:test_law_instruction //:test_workspace
```

The distribution scenario starts with opposing `solution` filters, reads a decision and a
historical norm, verifies the citation against an official-source fixture,
then reads the `recoursadmin` template target, submits LaTeX, polls the
compilation and receives a session-protected PDF link. LibreJustice, PISTE and
Gateway are fixture boundaries. The scenario exercises the actual MCP tools
and wire contracts.

## Protocol integration boundaries

The generic client and server share workspace guidance. Each provider owns
its specialized Skills and references, including the LibreJustice license
and adapted procedures for French research. Skill installation and MCP
resource discovery do not grant access to workspace data.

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
