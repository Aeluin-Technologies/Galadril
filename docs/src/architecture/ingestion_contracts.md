# Published ingestion contracts

## Publication and discovery

Registry owns the relationship between an immutable pipeline revision, its
source schema, its parser and the GOL binding of the first consuming block.
Gateway returns only destinations available to the current principal, group
and tenant. A catalog entry does not authorize an upload. Each operation must
resolve the current publication and check the caller's authority again.

Gateway and Intake share Vision's subscription limit of 100 published
pipelines per tenant, ordered by pipeline ID. Registry omits retired
activations. At the limit, clients must specify a pipeline, revision and
source in this window. A full page cannot prove an implicit match is
unique. Studio offers up to 256 authorized pipeline destinations. Library
scopes are added separately. Review the active window before publishing a
new pipeline that could displace an existing subscription.

For example, the following source accepts a single inspected text format.
The pipeline must also declare the direct consumer `describe`, reference
`notes` in its `input_from` and bind `example.notes::Note` in GOL.
The SDK example in `platform/plugin_sdk/examples/ingestion.py` targets
pipeline `research` and supplies `title` with the upload.

```json
{
  "id": "notes",
  "topic": "notes.raw",
  "group_id": "research",
  "match_pattern": "^[A-Za-z0-9_-]+/raw/research/[a-f0-9]{32}/[^/]+[.]txt$",
  "schema_path": "schemas/avro/text.avsc",
  "parser": "text",
  "content_types": ["text/plain"],
  "ingestion_block": "describe",
  "ingestion": {
    "destination": "research-notes",
    "ontology_id": "example.notes",
    "symbol_key": "example.notes::Note",
    "formats": [{"media_type": "text/plain", "extensions": ["txt"]}],
    "max_bytes": 65536,
    "metadata": ["filename", "size", "media_type", "sha256", "title"],
    "effects": ["store", "read"],
    "model_requirements": [{"slot": "notes.describe", "capability": "generation"}]
  }
}
```

The parser and declared media types must agree. Inline text is limited to
768 KiB to reserve space for the Avro envelope. Structured rows require
distinct identifiers within each file, including the zero-based fallback
used when a JSON record omits its identifier. Gateway intersects the
contract with its installed inspection capabilities. The first consumer's
logical model request is included in the projection. A conflicting capability
for the same slot fails admission. Tenant bindings select the actual model at
execution time. Unversioned addresses, credentials and provider choices have
no place in an upload declaration.

An approved Avro writer must preserve the authorization record, including
the GOL admission and relationship tuples. Binary sources also need a
complete observation with a payload reference. Only parsers that supply
inline records can use the older envelope. Validate the release against the
shared Avro schemas before deploying it.

Gateway derives filename, media type, byte count and SHA-256 from the
admitted upload. Additional declared metadata may contain personal or
confidential information. It stays in the tenant-scoped upload journal.
No automatic projection into S3 metadata, Kafka headers, model inputs or
downstream observations is authorized. Any future disclosure requires a
separate published data contract and a live authorization decision.

Registry projects the source's capability and release separately from those
of its consumer. Plugin manifests can reference a source using
`ingestion_requirements` entries with `slot`, `pipeline_id` and `source_id`.
A plugin cannot use this declaration to issue its own grant. A source may
also declare `secondary_ingestion` with a distinct matcher and destination,
the same ontology, only the `attach` effect and no model requests. Its
secondary objects remain subject to inspection and resource authorization.
They cannot independently trigger the pipeline. An attachment must belong
to the same owner, issuer, tenant, group, context and published source as
the triggering object. Its authorization target is resolved separately.
An attachment must remain admitted while the primary is being published or
has been published. A different pipeline revision cannot borrow it.

Set `ingestion_block` to a direct streaming consumer with the default
`manual` trigger. A scheduled or on-demand step cannot serve as the upload
entry point. Set the block's `params.gol_transfer_symbol_key` to the
declared symbol. Another consumer of
the same topic does not inherit the upload. For an existing Utils mailbox,
use the [distribution generator](https://github.com/Aeluin-Technologies/plugins/blob/d1119500d0db2c7cb33c297aa92eb5229941c138/plugins/utils/deploy/ingestion.py), bind the resulting
source to the approved consumer and republish. An installation grant on
`gol-authoring/<installation>` permits editor operations only. Physical
objects require their own journal entries and resource permissions.

For Library, project and temporary document scopes, publish the reserved
operator package `galadril.ingestion` per tenant through the ordinary Registry
save, validate and publish workflow. Use the exact source bytes at
`infrastructure/gol/ingestion.gol`, with logical path `ingestion.gol`. The
first line commits to the SHA-256 of `infrastructure/gol/ingestion.json`.
Update the projection, GOL source and approved service binaries together,
then republish. An obsolete or differently owned package cannot acquire the
new projection's permissions.

## Delivery and revocation

Intake requires version 2 of the private Gateway permit. Gateway rejects
missing, duplicate or unsupported versions before acting on the journal.
It retains the tenant, source revision, generation, symbol, block and
deployment fingerprint across renewals. A missing projection or changed pin
prevents settlement. Vision requires an authenticated record with
the binary CloudEvents 1.0 profile in `platform/vision/rust/CLOUDEVENTS.md`.
The event ID must match the authenticated key. Neither trace context nor any
CloudEvents attribute confers authority.

1. Gateway binds the inspected content to the principal, context, logical
   destination, publication and object version. A staging upload or S3 copy
   alone grants no right to process that content.
2. Intake treats an object notification as a hint. It verifies storage
   metadata against the Gateway journal through the authenticated permit
   endpoint. The storage marker identifies the inspected promotion. Gateway
   gives Intake a separate Kafka locator derived from the tenant, object and
   delegation using a dedicated HMAC domain. The journal stores only hashes
   of the marker and locator.
3. Intake reloads the pinned deployment, reads the object conditionally and
   checks its SHA-256 before parsing. Structured records must pass the same
   bounded syntax validation as the inspection worker. The observation
   contains the whole object's digest even when one file yields many rows.
4. Intake renews the publication lease at batch boundaries, authenticates the
   Kafka topic, key, publication coordinates and exact serialized bytes, then
   confirms delivery with Gateway. A terminal refusal stops further sends.
   A promotion conflict retries with bounded backoff and the same attempt.
   Unsettled failures leave the notification offset uncommitted.
5. Vision ingress rejects a missing, duplicated or invalid MAC before Avro
   decoding. Gateway checks the locator against the journal, revalidates
   the active destination, owner and GOL transfer, then returns a short-lived
   admission for the first block. The locator survives a Gateway restart or
   a Kafka backlog longer than the worker lifetime. A confirmed revocation
   settles the rejected record. A transport or authority outage leaves the
   offset pending. On resume, Gateway verifies the recorded context digest,
   uses the current time, drops interactive MFA and resolves the original
   destination again. A new publication requires a new admission.
6. GOL signs the exact input of direct inference, algorithm and language
   model routing commands. The worker verifies it before ledger lookup.
   Indirect scientific steps verify their parent's committed result in the
   execution ledger and reauthorize signed lineage, source access and the
   current block before execution. Workers do not hold the ingress signing
   credential. Scientific reads check the expected S3 identity and bytes
   before decoding. GOL
   checks the owner, marker, ETag and SHA-256 against the committed upload
   journal on raw reads, including related attachments.

A crash between broker acknowledgement and journal completion can replay
an observation. The source object version, record ID or row ordinal and
publication determine stable identities. Consumers check the execution
ledger and obtain fresh authorization before releasing a stored result.
All Gateway replicas must use the same GOL signing key. Drain partial sends
and outstanding deliveries before rotating that key. A new key changes the
locator produced by a retried read. Drain or re-admit unsigned deliveries
during rollout. Drain earlier headerless records through their original
receiver before replacing Vision. Verify each partition's committed position
and the downstream ledger. A rejected record can also advance an offset.
The operational key mounts and rotation procedure are in
`services/intake/README.md`.

## Verification

The Registry semantics and GOL publication suites cover mismatched contracts,
unauthorized packages and attachments. Intake tests exercise bounded reads,
revocation, conflicting publishers and changes of revision or content. The
Vision Kafka smoke fixture stages real data through Gateway, lets Intake emit
the authenticated frame and replays it with a single changed MAC bit. It
checks an explicit ingress rejection as well as model output, durable state
and caller isolation. Workload measurements now include Gateway completion,
inspection and Intake delivery after staging.

Run the declaration checks and live scenarios in separate BuildBuddy batches.
Use Linux runners with the repository's Docker integration environment for
the second batch. The browser test uses synthetic notes and checks the actual
same-origin PUT headers, keyboard controls, accessibility and reload.

```sh
bazel test --config=remote \
  //platform/plugin_sdk/examples:ingestion_test \
  //platform/registry:utils_approval_test \
  //services/gateway:gol_upload_test \
  //services/gateway/inspection:sandbox_test

bazel test --config=ci --config=ci-test \
  //tests/e2e:upload_browser_test \
  //tests/e2e:pipeline_lifecycle_test \
  //tests/e2e:embedding_spaces_test \
  //tests/e2e:vision_kafka_smoke_rust_local
```
