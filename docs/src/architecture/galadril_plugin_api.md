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
