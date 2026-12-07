# Vision Local deployment

The normal stack starts Rust ingress, the authorization outbox relay, and a
one-shot PostgreSQL schema provisioner. Provision the Local worker against
approved Registry publications before adding it. The ingress and relay do not
require a tenant or model fixture. The deployments consume the companion
`galadril-vision-native-ingress`, `galadril-vision-native-local`,
`galadril-vision-authz-relay`, and `galadril-vision-postgres-admin` release
images. Pin all four image digests from the same verified release when cutting
over an existing environment.

## Compose configuration

The development bootstrap writes private PostgreSQL provisioner and outbox
configuration files. For an independently managed Compose project, provide
`GALADRIL_VISION_POSTGRES_CONFIG_PATH` with the schema owner's PostgreSQL
connector and `GALADRIL_VISION_RELAY_CONFIG_PATH` with the maintenance-only
connector, private SpiceDB endpoint and token, and Kafka producers. Both files
use the `connectors` YAML key. The provisioner requires only
`connectors.postgres`. The relay requires
`connectors.postgres.{database,host,maintenance_user,maintenance_password}`,
`connectors.spicedb.{endpoint,token}`, and `connectors.kafka.brokers`.
Share the deployment's existing 32-byte GOL worker key with Rust ingress and
worker through `GALADRIL_GOL_WORKER_KEY_PATH`. Give the file owner read access
without exposing it to unrelated services.

To enable the Local worker from the development bootstrap, set these four
values together:

| Setting | Operator input |
| --- | --- |
| `GALADRIL_VISION_WORKER_CONFIG_PATH` | Read-only Rust worker JSON with `role: worker`, the intended Kafka lane, and approved tenant, pipeline, revision and step bindings. Configure the mounted GOL key and the same private Gateway and Registry origins as the ingress. |
| `GALADRIL_VISION_PROFILES_PATH` | Read-only JSON mapping a scientific profile ID to `tenant_id`, `pipeline_id`, `revision_id`, and `step_id`. Each identity must match the controller's binding. |
| `GALADRIL_VISION_SCIENTIFIC_CONNECTORS_PATH` | Read-only YAML with scoped scientific storage access. Grant only the required model, object and database operations. |
| `VISION_DATABASE_URL` | Runtime connection for a non-owner, non-superuser role subject to execution RLS, with only the ledger privileges required by the configured workloads. |

Enable Compose profile `vision-local-worker` for direct Compose use. A
scientific runtime block uses mode `local`, program `/app`, and arguments
`--profiles /etc/galadril/profiles.json --connectors /etc/galadril/connectors.yaml`.
The worker JSON explicitly controls the scientific child's environment and
capacity. Native-only steps do not need a scientific runtime block. Keep
migration, maintenance, registry administration and object-store root
credentials outside the worker's mounts and environment.

## Kubernetes configuration

Provision the schema using the separate `vision-postgres-job.yaml` and an
operator-supplied Secret `vision-postgres-admin` with key `postgres.yaml`.
Confirm the Job has succeeded before starting the worker and outbox relay.
The standard Kustomization references only the long-running workloads.

Provide these Vault data values for the standard manifests and their matching
VaultStaticSecret restart targets:

| Secret | Keys | Workload |
| --- | --- | --- |
| `vision-local-worker` | `vision.json`, `profiles.json` | Rust worker |
| `vision-local-scientific` | `connectors.yaml` | Rust worker and its scientific child |
| `vision-runtime` | `database_url` | Rust worker parent |
| `vision-authz-relay` | `relay.yaml` | Outbox relay |

The Kubernetes worker uses Service DNS, the mounted
`/run/gol-worker-secrets/worker-key`, and
`--connectors /run/vision-scientific/connectors.yaml` for the scientific
child. The compiled ingress configuration uses the private Gateway and
Registry Service ports.

## Cutover order

Verify the selected immutable publications and drain the existing consumers
before exchanging images on the same topics and consumer groups. Preserve
Kafka offsets and the PostgreSQL execution ledger. Verify the migration before
resuming consumption and keep the configured worker lane aligned with the
published commands it owns. Give each additional lane its own worker config and
consumer group.

| Failure | Owner and recovery |
| --- | --- |
| Missing PostgreSQL migration or unsafe execution role | The provisioning command must succeed before Compose starts the worker and relay. The Rust ledger verifies RLS and the migration before Kafka consumption. The relay checks its exact outbox grants before flushing. |
| Missing or incorrect immutable publication | Registry remains authoritative. The worker refuses startup before Kafka consumption if its configured binding is invalid. |
| Outbox temporarily unavailable | PostgreSQL retains the pending records. The relay retries independently of the scientific workers. |
