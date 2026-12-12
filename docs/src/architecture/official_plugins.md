# Official plugin runtime contract

Galadril's public contracts are shared by all plugins. The official Law and
Utils implementations are independent Python distributions. Deploy each
reviewed artifact only to the hosts that use it. Core Gateway, Registry,
Intake, Vision, Scribe, Workspace MCP and Studio builds do not need either
distribution.

| Distribution | Contents | Deployment |
| --- | --- | --- |
| `galadril-plugin-sdk` | Typed manifests, schemas, extension bindings and resource provenance contracts. | Shared dependency of plugins and hosts. |
| `galadril-plugin-runtime` | Discovery and validation, factory loading, generic worker lifecycle and ingestion support. | Shared host infrastructure. An empty inventory is valid. |
| `galadril-plugin-law` | Legal ontology packages, Skills and contexts, templates, legal MCP provider and ChatGPT client packaging. | Load the reviewed package in the chosen host. The separately published Law MCP image layers the provider on Workspace MCP. |
| `galadril-plugin-utils` | Mail ingestion, mailbox management, mail record schema and GOL modules. Its manifest supplies declarative Studio settings. | Deploy the opt-in worker and its descriptor/schema mounts. Approve the frontend descriptor with the source release and activate it per tenant. |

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
