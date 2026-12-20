# Run one logical model step for three tenants

[Registry](../../../registry/README.md) owns the model catalog. [Gateway](../../../../services/gateway/MODEL_SECURITY.md) owns provider credentials, authorization and usage. [Vision](../../../vision/scientific_worker/README.md) runs approved local adapters on its existing Ray cluster. The profiles below are initial configurations for empty accounts. Keep subsequent edits in Studio so the current revision remains the write fence.

## Provision the existing services

Apply the Gateway database migrations, the Vision Ray journal schema and the existing Gateway Vault setup. Keep a single Registry writer on a persistent snapshot volume. Give Vision read-only access on every eligible Ray node. Scribe also needs the trusted read-only mount for the optional [isolated privacy binding](../../../../machine-learning/scribe/README.md#pseudonymized-execution-contexts). Keep drivers and actors in the trusted deployment boundary and disallow arbitrary user jobs. The runtime forbids tenant-supplied Python and remote code loading. A namespace provides scheduling isolation only.

For Compose, use [the model override](../../../../infrastructure/docker/models.yaml) with the normal environment and the published native Vision Ray CPU image. Provide the following inputs through the deployment operator.

* Set `GALADRIL_RAY_WORKER_IMAGE`, `GALADRIL_MODEL_SNAPSHOT_DIR`, `GALADRIL_MODEL_PLATFORM_OWNER=tenant:user` and the controller-only `VISION_RAY_JOURNAL_DATABASE_URL`. The owner also needs administrative rights in that tenant.
* Create independent 32-byte random **binary** files in the Compose secrets directory named `model-scribe-key`, `model-vision-key` and `model-ray-key`. Mount only the indicated files for each service. Provision Ray's own token separately as `ray-token`. Restrict access to the workload UID. Keep this directory outside source control.
* Use the existing [managed worker configuration](../../../../infrastructure/kubernetes-overlays/vision-ray/README.md). Set the operator's published inference profile, journal scope, connector paths and the following entries inside the driver's explicit `runtime.environment`. The controller clears its inherited environment. Only one driver may bind this listener on a given host. Budget CPU for both scientific workers and resident models.

```json
{
  "RAY_AUTH_MODE": "token",
  "RAY_AUTH_TOKEN_PATH": "/run/vision-ray/token",
  "GALADRIL_MODEL_RAY_BIND": "127.0.0.1:8409",
  "GALADRIL_MODEL_RAY_KEY_FILE": "/run/model-secrets/ray-key",
  "GALADRIL_MODEL_RAY_MAX_RESIDENTS": "2",
  "GALADRIL_MODEL_ARTIFACT_ROOT": "/var/lib/galadril/model-snapshots",
  "GALADRIL_MODEL_GATEWAY_URL": "http://127.0.0.1:8081",
  "GALADRIL_MODEL_WORKLOAD_KEY_FILE": "/run/model-secrets/vision-key"
}
```

```sh
cd infrastructure/docker
docker compose -f docker-compose.yaml -f models.yaml --profile vision-local-worker up -d
```

For Kubernetes, use the [models overlay](../../../../infrastructure/kubernetes-overlays/models/kustomization.yaml). Pin the Ray CPU image built for this release. Supply the `model-snapshots` read-write-many claim, `model-operator` ConfigMap with `owner` and optional `routes`, `model-workloads` Secret with three binary keys, `vision-ray-auth` Secret with `token`, `vision-runtime.journal_database_url` and `vision-ray-worker` Secret with controller configuration and scientific profiles. Use `0.0.0.0:8409` and `http://gateway:8081` for the two driver addresses. The internal Service selects the existing worker. The waypoint only admits Gateway on the inference path. Keep port 8409 off public ingress. Validate all operator-approved private routes against the network segmentation rules in the Gateway guide.

### Workload addresses and offline exports

The model client accepts the local proxy at `http://127.0.0.1:8081`
or the internal service at `gateway:8081` or
`gateway.galadril.svc.cluster.local:8081` over HTTP or HTTPS. Use mesh TLS
for internal HTTP. Configure provider destinations in Registry only.

For [disconnected Vision assignments](../../../vision/orchestration/DEPLOYMENT.md),
the host must separately authorize export and map the tenant's resolved
local deployment to an immutable target and the enrolled engine. Record
the Registry revision with that assignment. A remote model identity does
not identify exportable weights. Keep provider credentials on Gateway.
The disconnected director does not perform this mapping automatically.

## Stage public snapshots

The lockfiles [snapshots.json](snapshots.json) and [tenant-snapshots.json](tenant-snapshots.json) contain the upstream Git revisions and expected SHA-256 values. Fetch only the listed files at those revisions outside the repository. The Qwen [generator](https://huggingface.co/Qwen/Qwen3-0.6B-GGUF), [encoder](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF) and [reranker](https://huggingface.co/ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF/tree/a02f48bb4f057028298c21fa033da2b30d7742d5) declare Apache-2.0. The [BGE ONNX conversion](https://huggingface.co/onnx-community/bge-reranker-v2-m3-ONNX) cites the [Apache-2.0 upstream model](https://huggingface.co/BAAI/bge-reranker-v2-m3). Its conversion card has no separate license declaration. Retain the upstream notices and confirm conversion provenance before redistribution.

The [staging example](../../../../tests/e2e/test_model_runtime.py) downloads each pinned file anonymously, verifies its bytes and uploads the canonical manifest last. For a deployed installation use the authorized S3 client and restricted prefix for the account. The test credentials belong only to the disposable RustFS instance. Use `Snapshot.destination`, `Snapshot.manifest` and `Snapshot.target().artifact.weights` from [profiles.py](profiles.py). Stage the three platform pins in `models/staging/platform/<weights>/` and the replacement reranker under `models/staging/tenants/<tenant_id>/<weights>/`. The generation file is renamed to `model.gguf`. No weight belongs in a Git diff, prompt, plugin or pipeline.

## Register and assign

From the repository root, run one command per account. Use the existing authenticated Gateway token for that account at the private terminal prompt. The external-provider commands then request the bearer credential separately. Never pass a credential on the command line. The script refuses populated profiles. If Vault enrollment fails after publication, the connection remains unusable until enrolled in Studio. No alternate provider is tried.

```sh
uv run --package galadril-pipeline python platform/pipeline/examples/models/enroll.py https://studio.example.org platform
uv run --package galadril-pipeline python platform/pipeline/examples/models/enroll.py https://studio.example.org openai
uv run --package galadril-pipeline python platform/pipeline/examples/models/enroll.py https://studio.example.org mistral --private-origin https://models.example.org
```

| Account | Effective embedding | Generation | Reranking |
| --- | --- | --- | --- |
| A with an empty tenant profile | Platform Qwen3 | Platform Qwen3 | Platform BGE |
| B running the OpenAI command | Tenant text-embedding-3-small, 1024 dimensions | Platform Qwen3 | Platform BGE |
| C running the private command | Platform Qwen3 | Tenant Mistral on scribe.generation | Tenant Qwen3-Reranker |

The third example describes an operator-approved private server speaking the Mistral chat protocol under `/v1`. Its identifier and declared revision must match the installed model. The isolated automated checks use a TLS peer with simulated Mistral responses. The OpenAI deployment is a declaration. Neither provider exposes a verified weight digest.

### Deploy retrieval without Qwen or BGE

For a fresh account, use the alternative below to bind **both** retrieval capabilities to authenticated HTTPS endpoints. Substitute the actual vLLM reranker identifier and an operator-approved HTTPS origin. The terminal prompts separately for each provider. No platform models or staged weights are needed for these two operations.

```sh
uv run --package galadril-pipeline python platform/pipeline/examples/models/enroll.py \
  https://studio.example.org openai --reranker-origin https://ranking.example.org \
  --reranker-model cross-encoder
```

To rotate an existing connection, use Studio's credential action. To replace a reranker, register its deployment, select it in **Bindings** for `reranking` and leave the embedding pair untouched. Resolve `document.embedding` before and after the edit and compare the space identifier. Revoking the new credential must make ranking fail. A configured relevance threshold cannot be satisfied with unranked results.

## Use the same pipeline

Import [pipeline.json](pipeline.json) in each tenant's workspace. Bind the inference step to the approved ontology. Replace the example package in `ingestion.ontology_id` and set both `ingestion.symbol_key` and `params.gol_transfer_symbol_key` to the same published symbol. Authorize the source for transfer to the model. Publish with the existing Studio review workflow. A deployment profile for the scientific worker must address the exact publication and step. Upload a UTF-8 `.txt` article of at most 768 KiB to the `articles` destination in the `default` group. Gateway allocates the path nonce. The step uses `entity.embedding` and declares no provider. The tenant resolves its own encoder when it starts the operation. For plugins, declare the same logical requirement in the SDK manifest's `model_requirements` list. A declaration gives no access to the Vault or to the internal workload port.

In **Models & Providers → Usage**, resolve the slot and compare its owner and revision. Inspect the provider, request count, token total, error count and latency. Missing cost information remains unknown. A failed transfer or provider cannot select another deployment. New jobs use the latest profile. A change during an admitted operation invalidates its release check and preserves the original receipt. Rotate credentials independently of encoder identity.

Reindex authorized historical sources into the new space by submitting the indexing pipeline again after an encoder change. Track both profiles until the new space has sufficient coverage. Use the original space when reading old observations and retain the same space across reranker-only changes. See the [PostgreSQL reindex test](../../../vision/tests/postgres/profiled_branch.py).

## Verification

Run the following targets with the project's BuildBuddy configuration. The runtime check needs isolated Docker, public artifact downloads, at least 30 GB free space and enough memory for the controller and Ray processes. Provider keys are unnecessary.

```sh
bazel test --config=ci --config=ci-test \
  //platform/pipeline/examples/models:test_profiles \
  //platform/vision/scientific_worker:test_model_ray_live \
  //platform/vision/tests/postgres:test_eskg_contract_e2e \
  //services/gateway:gateway_test \
  //tests/e2e:model_profiles_test //tests/e2e:remote_models_test \
  //tests/e2e:model_runtime_test
```

The administrative check uses three authenticated sessions and no inference.
`remote_models_test` starts the packaged Scribe client without a Ray worker
or local weights. It changes the ranking binding between two calls and
checks the encoder receipt across rotation and revocation.
`model_runtime_test` uses real RustFS imports, Registry publications, Kafka
events and the existing CPU Ray worker. The two tenants publish the same
source and step. Their receipts must describe distinct spaces. The third
tenant exercises an imported reranker and a private chat route.
The HTTPS servers simulate OpenAI, Mistral and vLLM responses and enforce
separate test credentials. Their token counters represent fixture values.
Set `--test_env=GALADRIL_E2E_REMOTE_PIPELINE=1` for the remote-only variant
of the pipeline check. It requires no download of weights.

The smoke checks measure contract validity, actor reuse, ordering and tenant isolation on synthetic inputs. They do not measure model quality on unseen data. Audit the execution ledger for a denied release, compare its immutable receipt with the active binding and verify the Vault revision. If processing stalls, inspect the driver capacity and object-store pressure. Never enable request-body logging for these routes.
