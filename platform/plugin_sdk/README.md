# Plugin instance contracts

The [Plugin API](../../docs/src/architecture/galadril_plugin_api.md) describes release approval and activation.
An approved `FrontendDescriptor.business_context` names a GOL package, local root entities, traversable relations, the document-link policy, a node bound and requested vault slots.
The declaration narrows the available data. Gateway rechecks activation, ownership and authorization on each operation.

## Host and worker boundaries

A trusted application host builds `galadril_plugin_runtime.instances.GatewayInstances` with an operator-controlled HTTPS GraphQL endpoint, the authenticated tenant and actor, the activated capability ID, version and installation revision, the selected workspace UUID, and the approved `BusinessContext`. The host supplies a dedicated asynchronous HTTP client and a credential provider for that actor. The provider runs on every call. Keep the provider, client, headers, payloads and private projections out of worker processes, telemetry, caches and conversation history. The runtime exposes fixed operations and refuses redirects.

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

`commit_proposal` verifies the entire normalized proposal against the approval before sending `commitPluginInstance`. A proposal cannot retire or migrate data. Direct host edits use `commit` with the last observed revision. Creation expects zero. Every edit replaces the entire body. An explicit migration supplies the previous `DefinitionPin` in `migrate_from` and the new published pin in `definition`. Reconcile a timeout or transport failure with the original identity and command. A changed request needs fresh review and a new request ID.

## Typed data and reads

`galadril_plugin_sdk.instances` provides strict Pydantic contracts. Use tuples in Python or `model_validate_json` for JSON arrays. GOL integers use exact decimal strings. Relations group canonical UUIDs by role. Documents use 32 lowercase hexadecimal Library identifiers. An assertion references a supplied field and an attached document. Gateway validates the complete record against the compiled definition and checks references and permissions.

| Operation | Purpose |
| --- | --- |
| `describe(symbol)` | Retrieve the current immutable pin and authorized schema in `projection`. |
| `get(instance_id)` | Load an authorized revision. |
| `search(InstanceSearch(...))` | Select by symbol, exact field values, direct link or document ID. Supply the last instance ID in `after` for pagination. |
| `graph_search(InstanceGraphSearch(...))` | Supply an entity `instance_id`, a short `query`, one or two distinct approved `space_ids` and an optional `limit` (SDK default 1). The response contains ordered `InstanceHit` references. Recheck access and revision with `get` before using a hit. |
| `context(instance_id)` | Load a bounded entity neighborhood for an authorized human. |
| `model_context(instance_id)` | Request separate model authorization. Re-admit before graph processing and before disclosing results. |

These reads use `pluginContext`. Contexts reject duplicate nodes, mixed generations, mismatched scopes and excessive node counts. An `InstanceRejected` exception carries no upstream error body. A denied model request has no human fallback. The host must discard stale results after revocation.

The client bounds a page or context response at 9 MiB. This accommodates up to 64 records with 64 KiB bodies, GraphQL string escaping and record metadata. Other GraphQL responses are limited to 4 MiB and vault receipts to 4 KiB. Smaller pages can be selected with `InstanceSearch.limit`.

## Vault use

A `VaultReference` carries a UUID and a revision. The owner provisions values through the dedicated vault surface. Plugins may request a specific purpose with `VaultIntent`. For a declared secret slot with `service_use`, the authenticated host can call `await client.pseudonymize(intent, identifier)`. Gateway computes the pseudonym internally and the host checks the returned reference and revision. The input identifier and the resulting pseudonym remain protected data. The SDK has no plaintext read or arbitrary delivery API. Document injection, export, transmission and model intents need their own authorized sinks and cannot invoke pseudonymization.

The focused Bazel test is `//plugins/tests:instance_sdk_test`. It uses a simulated HTTP transport to exercise the client boundary. Deployment qualification additionally requires a live Gateway, Registry, PostgreSQL, authorization services and object storage.
