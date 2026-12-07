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
The current operator catalogue is loaded from a read-only mount at Registry
startup. Activation and revocation update tenant state without recompilation.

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

These are qualification conditions. Record runnable tests, exact revisions
and artifact identities as their corresponding paths are integrated.
