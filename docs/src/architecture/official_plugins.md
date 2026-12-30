# Official plugin runtime contract

The host runs without the official distributions. An operator selects
the artifacts for each deployment, reviews their capabilities and publishes
the required GOL modules. Tenants then activate specific releases.

| Distribution | Contents | Deployment |
| --- | --- | --- |
| `galadril-plugin-sdk` | Typed manifests, schemas, extension bindings and resource provenance contracts. | Shared dependency of plugins and hosts. |
| `galadril-plugin-runtime` | Discovery and validation, factory loading, generic worker lifecycle and ingestion support. | Shared host infrastructure. An empty inventory is valid. |
| [`law`](https://github.com/Aeluin-Technologies/plugins/blob/e047a807864fd1f3b8b93c77cb4f99c278a4cf8c/plugins/law/src/galadril_plugins/law/README.md) 0.5.0 | Legal vocabulary, neutral case opening and case records. | Independent foundation. An optional correspondence module uses Utils. |
| [`contentieux_administratif`](https://github.com/Aeluin-Technologies/plugins/blob/e047a807864fd1f3b8b93c77cb4f99c278a4cf8c/plugins/contentieux_administratif/src/galadril_plugins/contentieux_administratif/README.md) 0.5.0 | French procedure, evidence proposals, research provider, specialist teams, pleadings and templates. | Install alongside Law. Load the provider only on a host intended for legal research. |
| [`contentieux_judiciaire`](https://github.com/Aeluin-Technologies/plugins/blob/e047a807864fd1f3b8b93c77cb4f99c278a4cf8c/plugins/contentieux_judiciaire/src/galadril_plugins/contentieux_judiciaire/ontologies/README.md) 0.5.0 | Separate judicial and criminal modules and isolated review contexts. | Install alongside Law, independently of administrative litigation. |
| [Utils](../operations/utils_email.md) | Mailbox configuration, connectors, message and attachment records, delivery and mail ontology. | Activate the descriptor and deploy the reviewed worker with its own credential authority. |
| [ChatGPT client](../../../integrations/chatgpt/) | Portable connection to the deployed workspace and its authorized tools. | Build separately from the server and from application distributions. |

## From publication to a working application

The extraction in PR 199 separated distribution discovery from the host.
PR 200 supplied persistent records, exact publication pins and scoped context.
The following constraints affect deployments based on those releases.

- The activation revision used to identify both permission epoch and storage.
  Use [installation recovery](plugin-installation.md) before upgrading an
  existing release. The service cannot infer a discarded installation UUID.
- Configure [resource authorization](gol-instance-authorization.md). A
  record ID must be reserved by Gateway with live workspace, source and GOL
  access. Only the authenticated host can provision the narrow writer grant.
- Preserve the [ontology publication order](plugin-ontologies.md). Upgrading
  a group with cycles requires a [reviewed atomic migration](plugin-migrations.md).
  The migration keeps the original installation. Changing package ownership
  requires a separate review.
- Use the [vault](plugin-vault.md) for private fields and connector secrets.
  [Document rendering](plugin-documents.md) binds private values during
  compilation. A worker cannot ask for arbitrary entries or read the vault key.
- Select an authorized [record context](plugin-instances.md). Sharing fields
  with a model requires a separate user decision and transfer approval.
  Recheck document and retrieval permissions before returning any result.

### Installing a specialization

In the [distributions repository](https://github.com/Aeluin-Technologies/plugins/blob/e047a807864fd1f3b8b93c77cb4f99c278a4cf8c/README.md),
select the exact reviewed sources for these versions and verify the BuildBuddy
image digests. The test corpus is not a release or a tenant grant. Run `//:law_approval` with
`--image-digest` and the neutral proposal digest. Pass the resulting catalog
on standard input to `//:administrative_approval` with
`--existing-catalog` and its own `--image-digest`. Both commands generate
operator review material only. Review the merged catalog and deploy it using
Registry's ordinary approval configuration. Keep existing releases needed for
rollback. Never replace an approved digest in place.

Publish the reviewed Law modules and activate `law.algorithm.open_case`
0.5.0 before activating the dependent application. Publish the administrative
module with its exact imports. The provider owns type definitions. Each
application has its own record namespace. The administrative workspace opens
its own cases using those public definitions. It does not automatically see
cases opened in a different installation. To add a jurisdiction, publish a
new package with its own imports, dependencies, contexts and release bindings.

### Deploying MCP

Use the [Python MCP hub](../../../services/mcp/README.md) to compose reviewed
providers. Keep the ChatGPT package independent of the installed inventory.
The operator controls which providers are available. Caller authorization,
tool consent and audience checks remain in force for each request.

The runtime discovers installed manifests, validates namespaced ownership and
exact versions, and resolves declared dependencies. Public discovery exposes
metadata. Factory loading stays inside the declared package namespace. Set
`GALADRIL_PLUGIN_ALLOWLIST` if a host should select a specific set of
installed packages. Explicitly listing an absent package fails configuration.

The pipeline editor reads the authenticated live catalogue and pins selected
capability versions in sources and steps. Gateway validates normalized
parameters and current activation on composition, creation, update and
publication. An `algorithm` step selects a capability by ID. An inference
step may select a registered model in place of a built-in model name.
Scribe model factories provide a model and provider metadata. Their
capability IDs serve as aliases for compatible operations.

Native `route` steps select regex or SLM routing. The `branches` map connects
declared labels to immediate downstream step IDs, and the durable step result
stores the selected branch. A model cannot add a DAG edge or authorize an
effect. See [native pipeline branch routing](pipeline_routing.md).

Ingestion validates tenant ownership and source provenance. Selectors can
combine group, MIME type and object-name pattern. The source schema and
parser are versioned separately from MIME. One storage event can match
sources in multiple authorized publications. Ambiguous source matches
within one publication fail closed.

A plugin worker is a separately deployed process with bounded cooperative
shutdown. Its operator supplies workload identity, credential storage, group,
network policy and resource budgets. The ingestion client obtains an
owner-scoped staging upload and finalizes it through Gateway before
acknowledging a durable checkpoint. Credentials for Gateway stay off
presigned storage uploads. A worker should reconcile ambiguous mutation
outcomes before retrying.

[Utils installation](../operations/utils_email.md) documents read-only mailbox
collection and the authorized configuration UI. Historical mail resources
continue to follow their existing access and retention rules. The
[Plugin API](galadril_plugin_api.md) documents release activation, application
extension contracts and declarative Studio contributions.
