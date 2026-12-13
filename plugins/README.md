# Official plugins

[Law](law/src/galadril_plugins/law/README.md),
[French administrative litigation](recours_contentieux_administratif/src/galadril_plugins/recours_contentieux_administratif/README.md),
[civil and criminal litigation](contentieux_judiciaire/src/galadril_plugins/contentieux_judiciaire/README.md)
and [Utils](../docs/src/operations/utils_email.md)
are independently buildable distributions. Each owns its manifest, implementations and domain resources.
The [Plugin SDK](../platform/plugin_sdk) owns the shared contracts. The
[plugin runtime](../platform/plugin_runtime) discovers installed
`galadril_plugins/<id>/plugin.json` resources, validates the selected inventory
and resolves its bindings. Discovery neither imports executable factories
nor starts external-account integrations.

Each manifest supplies `schema_version: 1`, `id`, `version`, optional
exact-version plugin `requires`, public `capabilities` and an exact
`bindings` map. A binding can identify a pipeline factory, a Scribe toolset
or model factory, a packaged Skill, or an input service. The owning package
namespace is `galadril_plugins.<id>`. Build and deploy only the distributions
that each host uses.

A pipeline factory receives `(PluginScope, PipelineStep)` and returns an object
with `async execute(command, step) -> dict[str, JsonValue]`. The scope comes from
trusted tenant/pipeline/revision composition, never command attributes. Select
model, algorithm and output implementations through `capability_id`.
An inference model capability replaces the built-in `model` lookup entirely.

Scribe factories return native PydanticAI toolsets. Packaged Skills become native
workflow Skills. Existing explicit tool selection, model compatibility, human
approval and delegated Gateway authorization remain in force. Discovery adds no
external-action permission.

The host implements branch routing. See
[Native pipeline branch routing](../docs/src/architecture/pipeline_routing.md) for
regex, Scribe-backed decisions, model fallback and complete YAML examples.

A plugin input declares a public `input` capability with `step_type:
source`, a binding such as `{"service":"listener"}`, and a `services` entry
such as `{"listener":"galadril_plugins.example.listener.Service"}`. Its factory
receives deployment environment and returns an object implementing
`async run(stop: asyncio.Event) -> None`. The service owns its connections and
must release them in `finally`, including on cancellation or failure.

Select the installed plugin and declared worker when starting the runtime.

```sh
galadril-plugin-service example listener
```

SIGINT and SIGTERM set the stop event. Service failures exit the worker so its
orchestrator can restart it. The worker exports OTLP traces, metrics and logs.
Use the normal authorized Gateway upload/finalization flow to ingest documents;
direct S3 writes do not supply the scoped ingestion delegation required by Intake.
Give the service an account restricted to the intended tenant and input group.
Service deployment and credential provisioning are operator responsibilities.
Vision never spawns arbitrary programs or receives a container-management socket.

## Authoring and compatibility

The pipeline editor's **Add a plugin block** action reads Gateway's authenticated
catalog. It offers installed pipeline input, model, algorithm and output
capabilities, initializes declared parameter defaults, and keeps
`capability_id` / `capability_version` in YAML exports. Parameters with scalar
properties have form controls; complex structures use the advanced JSON editor. The schema can describe a resource selector
with `resource-select-v1` and publish condition fields with
`x-galadril-condition-fields`. Gateway revalidates the complete composed definition against the live deployed
inventory before creating, updating or publishing it. Missing capabilities,
changed versions, unmet dependencies and invalid JSON Schema parameters reject
the operation. Metadata discovery imports no executable factories.

A specialization declares its owner dependencies in `requires` with exact
distribution versions. Authored GOL imports pin *module* versions separately.
Use `ontology_dependencies` to identify a business context owned by another
distribution. The marketplace dependency selects the owner's reviewed release.
The owner and consumer have independent installations and workspaces.
A shared type grants no access to another installation's records.
See [publication order and migration](../docs/src/architecture/plugin-ontologies.md).

A model contribution targeting Scribe uses a `model` binding whose factory takes
its shared `httpx.AsyncClient` and returns
`galadril_scribe.plugins.RegisteredModel(model, config)`. `model` is a native
PydanticAI Model; `config` is a Scribe `ModelConfig` describing its provider and
public model name. Its capability ID becomes its unique Scribe model alias.
Aliases cannot collide with configured models. Such models are available to
conversations, document extraction and native SLM branch routing, including its
existing fallback policies. They are model choices, never tool selections.
A capability targeting both pipeline and Scribe supplies both factories.

Schemas use JSON Schema Draft 2020-12 and packaged local references only.
Non-source schemas validate plugin `params`; engine-owned trigger, cron and retry
settings are excluded. Input schemas validate normalized source defaults and its native topic,
selector, parser, source kind, group and content-type fields, excluding its ID
and capability reference. Connection endpoints, account credentials and process
settings belong to the worker deployment, never this source configuration.

The native compiler still enforces three transfers to other pipelines and 256
blocks in the expanded composition. It rechecks access to linked revisions and
rejects cycles. A plugin block in a linked pipeline receives that block's trusted
origin pipeline/revision while commands stay bound to the root execution.

## Authorized input delivery

`galadril_plugin_runtime.ingestion.IngestionClient` provides the upload protocol
for a connector. Construct it once with deployment-owned `IngestionSettings`, a
shared HTTP client and an async token provider. The provider is called for each
Gateway mutation to permit credential rotation. Supply the authenticated public
Gateway `/graphql` URL, the exact tenant/account subject, destination `group_id`
and an allowlist of presigned storage origins.

`await client.upload(content, name="message.txt", content_type="text/plain")`
first obtains an owner-scoped staging key, uploads bytes without forwarding
Gateway credentials or client cookies, and finalizes through Gateway. It returns
an `IngestionReceipt` only after finalization has established the ingestion
delegation. There are no automatic mutation retries. Advance the source's durable
checkpoint after the receipt and tolerate redelivery after an uncertain failure.
Use portable filenames and preserve business titles and dates inside the document's
metadata. The payload size, total delivery time and response sizes are bounded.
Select a dedicated ingestion pipeline with a source group and `source_kind`;
The source selector can also match content type.

## Deploying a worker

Use BuildBuddy to build `//plugins:images` for the amd64 and arm64 Utils
worker and `//plugins:recours_contentieux_administratif_mcp_images` for the optional French administrative MCP service.
The corresponding publication targets are `//plugins:push_utils` and
`//plugins:push_recours_contentieux_administratif_mcp`. Core image publication is independent. Install
reviewed manifest and schema resources through the chosen plugin overlay.

Run the following command on BuildBuddy to render an example deployment.

```sh
bazel run //plugins:deployment -- example listener \
  --image registry.example/example-connector@sha256:<digest> \
  --secret plugin-example --namespace galadril
```

The image must be pinned by digest. The referenced Secret supplies the plugin's
own account configuration and OTLP exporter settings. The deployment runs as a
non-root user with a read-only root, bounded resources, no service-account token,
and a 30-second termination grace period. The worker gives cooperative shutdown
20 seconds, then cancels the service. It uses `Recreate` to avoid overlapping
listeners during a rollout; connectors must still implement durable source
checkpoints and idempotent delivery. Replication and leader election remain
connector responsibilities.

Use the Gateway endpoint approved for the connector's credentials. The
standard public ingestion client uses Gateway's authenticated ingress.
The optional Utils worker uses the pinned private extension bridge.
Configure outbound access to the intended service, storage and OTLP
collector through the deployment network policy. Give the worker a
narrowly scoped account and keep auth material outside the package.

`//machine-learning/scribe/tests:packaged_plugins_test` stages a test-only reviewed
bundle into a fresh process and exercises actual startup discovery, independent
service loading, a scoped pipeline handler, packaged Skill/tool/model discovery
and native Scribe routing without paid model calls.

To render an opt-in Compose service, use `--format compose` with
`--environment-file ./.local/plugin.env` instead of `--secret`. Keep the environment
file outside version control. When ready, start the generated service.

```sh
docker compose -f plugin.json --profile plugins up -d
```

Add the required external network explicitly when the worker uses a private
deployment network. The generator never reads the environment file or starts a
service.

## Studio contributions

Add the capability's versioned `frontend` descriptor to the plugin
manifest. Describe pages, settings, widgets, forms and action references
through the public schema. Studio renders the approved descriptor using
its built-in components. For discovery before activation, supply separate
marketplace metadata for operator review. Include the requested permissions,
data categories and destinations for tenant consent.

Attach both descriptors to the exact Registry approval. Activation requires
an authorized tenant administrator. Studio discovers the authorized
contribution at runtime using the shared image. See the [Studio extension
contract](../docs/src/architecture/galadril_plugin_api.md#studio-extensions).
