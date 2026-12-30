# Plugin instance contracts

The [Plugin API](../../docs/src/architecture/galadril_plugin_api.md) describes release approval and activation.
An approved `FrontendDescriptor.business_context` names a GOL package, local root entities, traversable relations, the document-link policy, a node bound and requested vault slots.
The declaration narrows the available data. Gateway rechecks activation, ownership and authorization on each operation.

See the [ingestion example](examples/README.md#an-authorized-file-source)
for a typed source, plugin requirement and idempotent delivery through
Gateway. [Published ingestion contracts](../../docs/src/architecture/ingestion_contracts.md)
describe how the release is associated with its GOL symbol and model slots.

Use `FrontendDescriptor.analytics` to contribute
[analytical dashboard templates](../../docs/src/architecture/galadril_plugin_api.md#declaring-analytical-templates).
Declare source field mappings, dimensions, measures and visualization kinds.
Studio supplies data selectors under the current actor's authority.
The package round-trip and validation tests run in `//plugins/tests:frontend_contract_test`.

## Release studies

A `FrontendEntry` of kind `page` can carry up to 24 `FrontendStudy` objects
from [the frontend module](src/galadril_plugin_sdk/frontend.py). Use a dedicated
page with no actions, children, fields, layout, steps or results. Only include
public release material. Anyone with the package can inspect it. Studio lists
activated concrete study routes in the command palette under the current
actor’s authority. It uses the approved route and a local `study` identifier.

Each study pairs English and French context, assumptions, uncertainty, source
and units. Use 1–64 unique, ordered period labels, with one finite value per
period in each of 1–12 uniquely identified runs. Optional `StudyDetail`
rows each carry one translated cell per run in the same order. Authors must
keep time steps, populations and units comparable. Studio draws equally
spaced trajectories and shows the signed difference B minus A. It makes
no inference about causality, model equivalence or uncertainty.

Keep `linear` false unless the output is a verified zero-intercept response
to a single impulse. When true, the reader may multiply B by a signed factor
from −2 through 2. Compare full solves across that range before release.
The browser evaluates no expressions and cannot publish changes through
this contract. The 64 KiB descriptor cap and activation checks still apply.
Existing entries omit empty studies on serialization.

## Acquisition source contributions

The [sample manifest](examples/acquisition/plugin.json) declares an inert
connector in `acquisition_sources`. The array is optional in manifest schema
version 1 and follows the enclosing plugin release version. Empty inventories
are omitted on serialization. Each release may declare up to 32 entries with
distinct connector IDs. The SDK exposes each entry as `SourceContribution`.

| Field | Contract |
| --- | --- |
| `id` | Stable connector ID used for independent operator approval. |
| `title` | Plain label of 1–96 ASCII letters, digits, spaces, dots, underscores or hyphens, starting and ending with a letter or digit. |
| `component` | Catalogue component ID. |
| `kamelet` | Optional source Kamelet ID. Omit it or use null when absent. |
| `adapter` | Name of an operator-installed adapter. |
| `digest` | SHA-256 of the reviewed adapter bundle as 64 lowercase hex characters. The fixture uses a synthetic digest. |

All four identifiers use `[a-z][a-z0-9_-]{0,62}`. Keep route definitions,
expressions, endpoints, credentials and tenant configuration outside the
manifest. Adding a definition does not install code, activate a source or
grant data access. Operator approval must bind the exact reviewed manifest
and adapter artifact independently. An `ingestion_requirements` slot still
describes the destination of a plugin upload.

[Registry's projection](../registry/src/domain/source_plugin.rs) checks
declarations without executing plugin code. Archive review separately checks
packaged resources. Exercise the SDK fixture with
`//platform/plugin_sdk:acquisition_test` and Registry with
`//platform/registry:registry_test`.

## Process templates

An approved capability can contribute a process proposal in a dashboard.
The following fragment goes under `frontend.<capability_id>.analytics`.
The example measures counts of events grouped by activity. A count of table
rows would count distinct activities instead.

```json
{
  "visualizations": ["chart"],
  "dashboards": [{
    "id": "flow",
    "process": {
      "method": "galadril_inference.models.process.ObjectCentricProcess",
      "version": "1.0.0",
      "roles": [
        {"role":"event","field":"identifier","optional":false},
        {"role":"activity","field":"action","optional":false},
        {"role":"objects","field":"subjects","optional":false},
        {"role":"end_ms","field":"finished","optional":false},
        {"role":"start_ms","field":"started","optional":true},
        {"role":"ready_ms","field":"queued","optional":true},
        {"role":"resource","field":"agent","optional":true}
      ],
      "parameters": {"wait_limit_ms":60000,"required":"A,B"},
      "transitions": [{"source":"A","target":"B"}]
    },
    "definition": {
      "version":1,"title":"Event volume",
      "sources":[{
        "id":"steps","label":"Steps","grain":"activity",
        "input":{"kind":"pipeline","fields":[
          "action=@table.activities.activity","volume=@table.activities.events"
        ]}
      }],
      "fields":[
        {"id":"action","label":"Activity","source":"steps","kind":"text"},
        {"id":"volume","label":"Events","source":"steps","kind":"integer","unit":"count"}
      ],
      "measures":[
        {"id":"events","label":"Events","source":"steps","field":"volume","op":"sum","unit":"count"}
      ],
      "widgets":[
        {"id":"by_activity","title":"Events by activity","kind":"chart","rows":["action"],"columns":[],"measures":["events"]}
      ]
    }
  }]
}
```

`ProcessTemplate.features()` preserves the GOL field order.
`ProcessTemplate.discovery_parameters()` turns the optional role suffix
into `optional` and permitted adjacent pairs into `expected`. Both names
are reserved. Each compiled string fits 128 characters and the final
parameter map fits 16 keys. Include only fields the source actually supplies.
The implementation validates its own parameter semantics when invoked.

Each source projects one table using `alias=@table.<table>.<column>`.
A detailed partition may instead use
`alias=@table.<node>.<table>.<column>` with the exact 32-character node key.
The same key must be present in the selected authorized run. Use separate
sources for different grains. A process declaration requires
a table projection. It grants no right to load a model, inspect a report or
start a command. Keep parameters public and free of credentials. The host
binds live pipeline, step and run coordinates after active authorization.
Changing a role, transition, constraint or result contract changes the
approved frontend digest and requires review.

## Host and worker boundaries

A trusted application host builds `galadril_plugin_runtime.instances.GatewayInstances` with an operator-controlled HTTPS GraphQL endpoint, the authenticated tenant and actor, the activated capability ID, version, durable `installation_id` and live `activation_revision` from the [approved installation](../../docs/src/architecture/plugin-installation.md), the selected workspace UUID, and the approved `BusinessContext`. The host supplies a dedicated asynchronous HTTP client and a credential provider for that actor. The provider runs on every call. Keep the provider, client, headers, payloads and private projections out of worker processes, telemetry, caches and conversation history. The runtime exposes fixed operations and refuses redirects.

Use `workspace_kind="project"` only for a live Pengolo project. Supply its canonical hyphenated UUID in `workspace_id`. The host sends the tagged selector and checks the project namespace, installation and tenant on every returned record. Personal workspaces are the default. Vault calls require a personal workspace. The SDK cannot provision relationships. Use [Studio reservation or external provisioning](../../docs/src/architecture/gol-instance-authorization.md) before committing a new identity.

Isolated algorithms receive their existing approved input projection. They return an `InstanceProposal` containing a local symbol and body through the existing proposal worker. Vision inserts it under the deployment's `algorithm_results` output key. A trusted host selects that key and submits a separately reviewed command. This step requires an explicit approval or an authorized application policy. The worker cannot choose the host's target ID, generation, credentials, revision or scope.

```python
from galadril_plugin_sdk.instances import InstanceBody, InstanceCommit

# Trusted host. The request ID persists with this exact reviewed command.
description = await client.describe(approved_symbol)
command = InstanceCommit(
    instance_id=approved_instance_id,
    request_id=durable_request_id,
    expected_revision=0,
    definition=description.definition,
    body=InstanceBody.model_validate_json(approved_body_json),
)
saved = await client.commit_proposal(
    vision_result, output_key=published_output_key, approved=command
)
```

`commit_proposal` verifies the entire normalized proposal against the approval before sending `commitPluginInstance`. A proposal cannot retire or migrate data. Direct host edits use `commit` with the last observed revision. Creation expects zero. Every edit replaces the entire body. An explicit migration supplies the previous `DefinitionPin` in `migrate_from` and the new published pin in `definition`. For a reviewed set of linked upgrades, call `GatewayInstances.migrate(InstanceMigration(replacements=commands))` using [the linked migration contract](../../docs/src/architecture/plugin-migrations.md). Reconcile a timeout or transport failure with the original identity and command. A changed request needs fresh review and a new request ID.

## Typed data and host operations

`galadril_plugin_sdk.instances` provides strict Pydantic contracts. Use tuples in Python or `model_validate_json` for JSON arrays. GOL integers use exact decimal strings. Relations group canonical UUIDs by role. Documents use 32 lowercase hexadecimal Library identifiers. An assertion references a supplied field and an attached document. Gateway validates the complete record against the compiled definition and checks references and permissions.

| Operation | Purpose |
| --- | --- |
| `describe(symbol)` | Retrieve the current immutable pin and authorized schema in `projection`. |
| `get(instance_id)` | Load an authorized revision. |
| `search(InstanceSearch(...))` | Select by symbol, optional exact `instance_id`, field values, direct link or document ID. Supply the last instance ID in `after` for pagination. |
| `associate_document(source=..., document_id=..., digest_field=..., request_id=...)` | Trusted host only. Bind one selected Library file to an active entity with no attached files. The client reads the exact source, hashes the authorized download (1 byte through 32 MiB), and commits the matching SHA-256 assertion at the reviewed revision. Reuse the original inputs for retries. |
| `graph_search(InstanceGraphSearch(...))` | Supply an entity `instance_id`, a short `query`, one or two distinct approved `space_ids` and an optional `limit` (SDK default 1). The response contains ordered `InstanceHit` references. Recheck access and revision with `get` before using a hit. |
| `context(instance_id)` | Load a bounded entity neighborhood for an authorized human. |
| `model_context(instance_id)` | Request separate model authorization. Re-admit before graph processing and before disclosing results. |

Structured reads use `pluginContext`. Document association also requires an authorized Library download and `commitPluginInstance`. Contexts reject duplicate nodes, mixed generations, mismatched scopes and excessive node counts. An `InstanceRejected` exception carries no upstream error body. A denied model request has no human fallback. The host must discard stale results after revocation.

The client bounds a page or context response at 9 MiB. This accommodates up to 64 records with 64 KiB bodies, GraphQL string escaping and record metadata. Other GraphQL responses are limited to 4 MiB and vault receipts to 4 KiB. Smaller pages can be selected with `InstanceSearch.limit`.

## Vault use

A `VaultReference` carries a UUID and a revision. The owner provisions values through the dedicated vault surface. Plugins may request a specific purpose with `VaultIntent`. For a declared secret slot with `service_use`, the authenticated host can call `await client.pseudonymize(intent, identifier)`. Gateway computes the pseudonym internally and the host checks the returned reference and revision. The input identifier and the resulting pseudonym remain protected data. The SDK has no plaintext read or arbitrary delivery API. Document injection, export, transmission and model intents need their own authorized sinks and cannot invoke pseudonymization.

The focused Bazel test is `//plugins/tests:instance_sdk_test`. It uses a simulated HTTP transport to exercise the client boundary. Deployment qualification additionally requires a live Gateway, Registry, PostgreSQL, authorization services and object storage.

## Shared GOL packages

A business context may refer to a package exported by one other installed plugin.
Pin the exporting plugin release separately from its package version in the
consumer's manifest.

```json
{
  "requires": {"inventory": "1.0.0"},
  "ontology_dependencies": {
    "stock.items": {"plugin_id": "inventory", "version": "2.0.0"}
  }
}
```

The consumer declares `stock.items` as its business context ontology and leaves
the source files with the exporter. Include the exporter's exact capability
and release in the Marketplace installation dependencies. An external pin
must correspond to a context, and every required plugin of the shared package
must be available at its pinned version. Discovery quarantines duplicate
publishers, consumers with unavailable dependencies and dependent plugins.
Direct construction rejects an invalid deployment.

Use `galadril_plugin_sdk.approval.bind_ontology(manifest, capability_id, listing,
package=package_root)` to add the owner's approval fields. Supply the directory
containing `plugin.json`. Call the helper without `package` on a consumer.
Submit both entries in the same [operator catalog](../../docs/src/architecture/plugin-installation.md#shared-package-publication).

## Discovery projections

A published algorithm can use the version 1 input path
`data.prediction.partition.discovery` on a direct detector edge. Select that
projection in the approved binding. The worker receives a value, without
authority to fetch a different run. The scientific implementation remains
outside the plugin environment.

```python
from galadril_plugin_sdk.discovery import discovery_signals

def summarize(projection: object) -> dict[str, int]:
    """Propose a count over active comparisons in one approved scope."""
    return {"count": len(discovery_signals(projection))}
```

Set `active_only=False` to include explicit inactive comparisons. The
decoder checks the kind, metric ranges, comparison count, identities and
family adjustment. It does not interpret missing data, select a new scope
or release an effect. Use [the investigation policy](../vision/automatic-discovery.md)
to limit dispatch to active live reports. Use the existing proposal and
host approval paths for writes.

## Certified knowledge on a plugin instance

The SDK sends `expected_revision` on every read so a stale caller cannot
trigger publication at a newer head. See [ESKG v2](../../docs/src/architecture/eskg-v2.md)
for journal setup, locator migration and optional model questions.

Declare an entity with a String field named `observations` and an anchored
rules block in the same published module. The trusted host reads and replaces
one complete active instance. The existing instance body limit also applies to
the escaped JSON representation. Preserve other required fields, roles and
document assertions in every replacement.

```python
from galadril_plugin_sdk.knowledge import KnowledgeQuery, Observation, Observations

premises = Observations(rows=(
    Observation(predicate="Edge", arguments=("A", "B"), refuted=False),
    Observation(predicate="Edge", arguments=("B", "C"), refuted=False),
))
observation_field = premises.field_value()
question = KnowledgeQuery(program="Paths", predicate="Reach", arguments=("A", "C"))

# Save observation_field under observations in a reviewed InstanceCommit.
saved = await client.commit(approved)
answer = await client.knowledge(saved, question)
replayed = await client.knowledge(saved, question, proof=answer.proof)
```

Every operation obtains fresh credentials for the approved installation and
workspace. The SDK sends the selector through `pluginContext`. Gateway resolves
the complete record and rules, verifies the evidence, and performs live access
checks. The host checks the returned revision and receipt identity on recovery.
A question cannot supply facts. Keep the opaque proof, certificate and result
inside the authorized host boundary. They grant no execution or transfer rights.

An observation states its polarity explicitly. Opposed observations may
coexist. Exact duplicates are rejected. Only a successful query can return
`supported`, `refuted`, `conflicting` or `unknown`. A stale revision, denial,
timeout or malformed response raises `InstanceRejected`. No error becomes
a logical conclusion.

For a correction, review and submit a full replacement against revision N.
On the returned N+1 instance, call
`await client.knowledge(updated, question, previous_proof=answer.proof)`.
Use `Observations(rows=()).field_value()` to retract all premises explicitly.
Recovery and incremental correction are mutually exclusive. They require the
same tuple and generation and a fresh authorization decision. Never silently
retry without the requested evidence. See [the Vision host](../vision/README.md#approved-observations-and-certified-knowledge)
for worker output.

## Python pipeline contracts

Starting with SDK 0.2, import factory arguments and source declarations from
`galadril_plugin_sdk.pipeline`. The SDK exposes the same validated types used by
the host. The configuration library remains a transitive wheel dependency.
Obtain tenant and revision identity from the host-provided `PluginScope`.
Never infer authorization from a command or a source declaration.

## Registered workflow tools

Install the `scribe` extra for `galadril_plugin_sdk.scribe`. It supplies task
and result contracts, toolset declarations and a structural interface to the
host task graph. Scribe owns scheduling, accounting, checkpoints and execution.
Ordering a task does not release its output. Supply explicit input IDs to share
reviewed artifacts. Keep delegated credentials out of prompts and tool schemas.

## Wire contract for manifest consumers

[Manifest v1](manifest-v1.schema.json) is the Draft 2020-12 structural
projection of `PluginManifest`. The projection is usable without importing
Python or running a service. It describes the accepted JSON structure.
Runtime checks for ownership, dependency resolution, scoped resources,
policy and activation remain mandatory. A schema match grants no authority.

Export the projection from the exact SDK version under review. Serialize
`PluginManifest.model_json_schema()` as sorted, indented UTF-8 JSON.
Review compatibility before changing the versioned projection and run
`//platform/plugin_sdk:wire_schema_test` on BuildBuddy. Supply verified
bytes to consumers together with the SDK wheel.

## Scientific proposals

The [weather manifest](examples/science/plugin.json) and its
[GOL package](examples/science/weather.gol) describe a one-period persistence
forecast. Place both in `galadril_plugins/weather/` in an external wheel.
Add the following `handlers.py` there for the Python proposal worker.

```python
from galadril_plugin_sdk import ProposalHandler
from pydantic import JsonValue


async def propose(
    data: JsonValue, parameters: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    """Carry one nonnegative whole observation forward."""
    if type(data) is not int or not 0 <= data < 2**64 or parameters:
        raise ValueError("Expected one unsigned observation")
    return {"value": data}


handler: ProposalHandler = propose
```

Use the ordinary registered pipeline algorithm with an isolated `proposal`
binding and closed output schema. Under its `parameters_schema` use exactly
`type: object`, `additionalProperties: false` and the
[`x-galadril-science` annotation](science-v1.schema.json). Its operation is
a discovery label. The manifest ties the local target to exactly one required
contract in a packaged ontology. Each dependency of that package must be
pinned in the release. The SDK and Registry check the declaration. GOL
compilation, publication and linking resolve actual definitions and effects.
In particular, `contribute` cannot replace a model component on its own and
`certify` does not prove a result.

Discovery uses the capability catalog already visible to the caller.
For example, given an authorized `catalog` and the matching approved release
`manifest`, select a forecast and author its pipeline step as follows.

```python
from galadril_plugin_sdk import ScientificOperation, scientific_providers

forecast = next(
    entry for entry in scientific_providers(catalog)
    if entry.operation is ScientificOperation.FORECAST
    and entry.capability.id == "weather.forecast"
    and entry.capability.plugin_version == manifest.version
)
step = manifest.scientific_step(
    forecast.capability.id, step="predict", input_from=("rain",)
)
```

The step pins the capability release and selects
`weather.core::Forecast` for transfer. Projection v2 uses manual execution,
zero retries and no business parameters. Supply the observation through the
approved input projection. The host binds the immutable publication, GOL
projection, worker artifact and output key separately. Only an approved
worker can run the packaged implementation. Its output remains a proposal.
Each subsequent effect requires host authorization under the active tenant.

The annotation is language independent. The Python entry point above is
specific to the Python worker. Another worker must independently implement
the approved isolated invocation protocol and pass host qualification.
The manifest cannot install an interpreter, select an endpoint, grant
storage access or supply an executable command. Large samples belong in
authorized storage behind a reviewed projection. This example only handles
a scalar. It does not configure checkpointing, job scheduling or data access.

Keep acquisition in `acquisition_sources`, model deployment in Model Registry,
logical inference in `model_requirements`, and visualizations under `frontend`.
Releases without the annotation retain their existing behavior. Exercise the
example and rejection cases with `//platform/plugin_sdk:science_test`,
`//plugins/tests:plugin_registry_test` and `//platform/registry:registry_test`.
