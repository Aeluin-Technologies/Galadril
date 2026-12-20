# Operating the model broker

Gateway terminates provider authentication. The Registry owns model choice,
the Vault owns encrypted credentials and the driver owns Ray execution.
Treat the Registry channel, the Gateway process, Scribe and the Vision driver
as trusted infrastructure. Never give these identities to a model process,
plugin, Ray worker or interactive user.

## Administration

Tenant administrators manage their own profile. Platform operations additionally
require the session to match the deployment setting
`GALADRIL_MODEL_PLATFORM_OWNER=tenant:user`. Removing this setting disables
platform administration and use of platform provider credentials.

Create a fresh UUID v4 for each connection. Send JSON directly to
`POST /model-credentials/v1` under the administrative session. Set
`platform` explicitly. Supply the entire validated `connection`, including
its opaque UUID in `credential`. Never send the value via GraphQL or put it
in an endpoint. Disable request and response capture on the edge proxy.
A successful response contains only `reference` and `revision`.

| Supplied fields in addition to the scope | Effect |
| --- | --- |
| `secret` and optional `expires_at` in Unix seconds | Register |
| Neither `secret` nor `expected_revision` | Read current handle |
| `secret` and `expected_revision` | Rotate while retaining expiry |
| Only `expected_revision` | Revoke |

Changing the provider, protocol, destination, authentication scheme or
connection ID changes the Vault scope. Retain the old metadata until its
credential has been revoked. Removing the profile binding blocks new dispatch
but does not erase the Vault entry. Rotation invalidates in-flight disclosure
checks without changing encoder identity. Requests already sent to a provider
cannot be recalled. Use the existing Vault retention and key rotation
procedures and observe the [memory limitations](SECRET_MEMORY.md).

The connection endpoint includes the version prefix. Supply a raw token for
`bearer`, a raw value for `api_key` (sent as `x-api-key`), a
`user:password` pair for `basic` or the PEM certificate chain and matching
private key for `mtls`. The probe performs an authenticated GET on
`<endpoint>/models`. It only confirms that this route accepts the call.
A server without that route needs an inference test. The separate
`discoverProviderModels` query reads up to 2 MiB from this route. It returns
up to 100 identifiers, explicit capabilities and reported context lengths.
Missing capabilities produce an empty list. Discovery never changes a
binding or authorizes a new operation.

## Network policy

Only expose the administration endpoints to authenticated clients. Keep
`/internal/models/*` on a private, mutually authenticated network. Gateway
and each peer share one distinct 32-byte random key mounted read-only.
An omitted key disables the corresponding peer. Replace the paired processes
to rotate workload identities.

| Setting | Required path | Peer |
| --- | --- | --- |
| GALADRIL_MODEL_SCRIBE_KEY_FILE | /run/model-secrets/scribe-key | Scribe |
| GALADRIL_MODEL_VISION_KEY_FILE | /run/model-secrets/vision-key | Vision driver |
| GALADRIL_MODEL_RAY_KEY_FILE | /run/model-secrets/ray-key | Driver ingress |

Set `GALADRIL_MODEL_RAY_URL` together with the Ray key. Allowed values are
`http://127.0.0.1:8409` on the shared loopback network and
`http://vision-models:8409` inside the service mesh. Restrict ingress to
Gateway and enforce encrypted transport across machines.

Public API calls require HTTPS, a valid DNS hostname and exclusively public
DNS answers. Each request resolves and pins all addresses, ignores proxy
configuration and rejects redirects. For a private API, configure
`GALADRIL_MODEL_PRIVATE_ROUTES` as a JSON list in the deployment.

```json
[{"tenant":"acme","host":"inference.example.org","port":8443,"address":"10.12.4.18"}]
```

List every authorized address. The owner is the credential owner's tenant,
including for inherited platform models. Optional `ca_pem` selects a
dedicated CA certificate for that destination. Public trust roots are
replaced when an explicit CA is present. TLS hostname verification stays on.
A private route is an operator grant. Exclude Galadril control-plane,
cluster and metadata services at the network layer as well as when approving
addresses. Reassess grants before address reassignment. Providers necessarily
receive admitted inputs and authentication headers. Approve only providers
trusted with this material. Reflection checks cannot prevent a malicious
provider from encoding secrets in its output.

## Execution and retention

Each worker authenticates with the lowercase hexadecimal representation of
its mounted key in a Bearer header. The trusted worker derives the tenant
from the authenticated request or pipeline. Scribe can access only
`document.embedding`, `entity.embedding`, `document.reranking`,
`document.extraction`, `document.ocr`, `document.privacy` and `scribe.generation`,
each for its stated capability. Vision resolves logical pipeline slots
except the reserved privacy slot. Worker identities span tenants.
Compromise of a worker can consume another tenant's configured services.
Isolate these workloads and never accept caller-supplied tenant headers
at a public ingress.

Resolution issues a single-use receipt for that worker and tenant. Dispatch
requires a matching live Registry plan within five minutes. The broker
records actual provider consumption and then rechecks the plan and credential
revision before returning results. A successful provider execution can therefore
be billed even if authorization changes before disclosure. Deploy Gateway and
the Vision listener together with synchronized clocks. Both enforce an absolute
deadline. A deadline blocks late delivery but may leave a native kernel running
until Ray finishes cancellation.
Vision owns the GOL transfer authorization and release check. The broker
bounds a supplied effect deadline and echoes the request ID upon success.
The deadline headers alone confer no authorization.

### Isolated document preprocessing

Only Scribe may resolve `scientific` on `document.privacy`. The placement
must be a platform-owned `private` target with the `gliner` runtime and
the `private-sources` to `pseudonymized-text` contract. Gateway returns
the pinned artifact descriptors. Scribe verifies them and runs the
detector in its isolated environment. Original documents, detected
spans and pseudonymized output must stay out of both model RPCs.

After local verification, Scribe presents its original admission to
`/internal/models/execute` with exactly `{"verified":true}` as `input`.
The private branch has no payload or destination after validation. It
cannot open a provider credential, send a model request or invoke Ray.
Gateway consumes the admission once, records a request with empty
parameters and rechecks the full plan before returning the same receipt
and `{"confirmed":true}` as `output`. Scribe must withhold the result on
any failure. The acknowledgement records the trusted workload's claim
and current authorization. It cannot independently attest local execution.
Private HTTPS routes for external providers never qualify for this slot.

The tenant-scoped PostgreSQL ledger stores admitted and effective receipts,
validated execution settings and metering. Usage covers the last 30 days,
up to 100 groups ordered by request count. Missing cost or token data
remains unknown. A started request lacking completion after five minutes
counts as an error. The reporting window does not erase history.
During tenant deprovisioning, stop new traffic, revoke credentials and run
`SELECT purge_model_executions($1)` with the tenant identifier bound inside
a transaction already scoped to that tenant. The migration owner retains
execute access. Grant it separately to a dedicated purger only if needed.

## Generic HTTPS model endpoint

The `galadril_http` adapter sends `POST <endpoint>/execute` with exactly
`model`, `capability` and `input` in a JSON object. The model comes from the
effective route, including the separately bound query encoder. The provider
returns a JSON object with `output` and an optional `usage` object for
metering. For example, a two-step forecast exchange uses the following
request and response.

    {"model":"trend","capability":"forecast","input":{"observations":[1,2],"horizon":2}}
    {"output":{"predictions":[3,4]},"usage":{"total_tokens":8}}

Input fields follow the worker contracts in
`platform/pipeline/src/galadril_pipeline/model_contracts.py`. Each output
has exactly one field. Arrays preserve input order. Numeric data must be
finite. Text fields hold 1–16,384 Unicode characters unless specified below.
Batch sizes also obey the effective deployment's `max_batch`.

| Capability | Input fields and limits | Provider output field |
|---|---|---|
| generation | 1–128 `messages` with system, assistant or user role and text content, optional `temperature` 0–2 and `max_tokens` 1–131,072 capped by context | `text` of 1–1,048,576 characters |
| embedding | 1–32 `texts`, optional `query`, `purpose`, encoder pin `execution_id` and aligned `images` on image-capable index routes | `vectors`, one nonzero vector per text at the qualified width |
| reranking | `query` and 1–256 `documents` | `scores`, one number per document |
| vision | `image` and `instruction` | `description` |
| ocr | `image` and optional `language` up to 32 characters | `lines`, up to 4,096 text entries |
| transcription | `audio` and `format` selected from wav, flac or mp3 | `transcript` up to 1,048,576 characters |
| forecast | 2–65,536 `observations` and `horizon` 1–4,096 | `predictions` of exactly that horizon |
| scientific | 1–256 `features` vectors | `results`, one vector per feature row |

Vectors contain 1–4,096 numbers. Gateway applies the encoder instruction
once before sending text. The provider must avoid adding it again. Gateway
L2-normalizes each embedding, attaches the approved encoder and uses its
execution digest as `profile_id`. For reranking it uses the contract digest.
Provider-supplied proofs, extra result fields and conflicting pins fail
closed. These receipts identify the authorized route. They cannot attest
the provider's weights or the semantic accuracy of its output.

Encoded media is opaque to Gateway. Each nonempty media value and the
combined image batch have a limit of 34,952,536 characters. The provider
must verify the actual media format. The 40 MiB internal request cap and
8 MiB provider response cap still apply to the entire serialized message,
including escaped characters. This adapter accepts one complete JSON
response per request and does not stream partial results.

## Verification

The Gateway integration target includes a private HTTPS peer. Its ephemeral
CA issues a certificate for one simulated Mistral hostname. The test
substitutes DNS answers and exercises the production HTTPS client, provider
authentication, parsing, metering and refusal of redirects, mixed addresses,
foreign tenants, untrusted roots and mismatched server names. The peer
checks Bearer, Basic, API key and client-certificate requests for discovery
and inference. The mTLS route requires the exact admitted client certificate
after verification by the private CA. Missing, foreign, malformed and
untrusted identities must fail. The test exchanges short-lived client
identities through private files in the Bazel test directory, removes them
immediately after loading and suppresses HTTP request logs. The provider is
simulated and no commercial inference or weight evaluation occurs.

The protocol tests cover the supported text-only subset of the
[Mistral chat](https://docs.mistral.ai/inference/conversations/chat-completion)
and [embedding](https://docs.mistral.ai/api/endpoint/embeddings) APIs,
[OpenAI embeddings](https://platform.openai.com/docs/api-reference/embeddings/create),
[Cohere Embed](https://docs.cohere.com/reference/embed),
[Cohere Rerank](https://docs.cohere.com/reference/rerank) and
[vLLM reranking](https://docs.vllm.ai/en/v0.19.0/examples/pooling/score/).
Set `encoder.parameters.dimensions` only for deployments supporting explicit
output width. The broker always checks the resulting vector dimensions.

An unconfigured deployment may use the existing operator-provisioned
embedding catalog with its independently authorized runtime. Once a tenant
or platform model profile exists, even an empty one, an absent binding
cannot select that catalog. Storage and authorization failures propagate.
Changing the document space requires resubmitting `indexDocument` for the
affected sources. Resumed jobs discard stale progress before recomputing
vectors for a different space.
