# Disconnected analytics assignments v1

The Rust [director adapter](src/adapters/deployment.rs) publishes a device
assignment and accepts signed results without starting a worker service.
The [contract](src/domain/deployment.rs) reuses the worker resource and name
types. It has no executable, network destination, device path or actuator field.

## Operator boundary

1. Provision distinct Ed25519 keys for the director and each device. Enroll the
   device public key under a tenant out of band. Check the installed ABI and
   resource budget independently. A signed inventory proves possession, not
   hardware attestation. The host generates a fresh 32-byte random challenge,
   consumes it once and persists a per-device increasing assignment sequence.
2. Authorize the exact tenant, device, model transfer, GOL source disclosure,
   pipeline, operational limits and export window before signing. Pin each
   byte string with `Target::new` (SHA-256 and length). The simulated package
   uses a single self-contained GOL source. Registry remains the only owner of
   published GOLC generations. Integrating a tenant requires mapping authorized
   immutable Registry revisions and generations to this export and recording
   that mapping. No implicit grant comes from an ontology or a model.
3. `Identity::publish` verifies the signed inventory, challenge, audience,
   engine, resources and current window. Distribute the returned bytes as
   the TUF target `assignment` alongside objects named by lowercase SHA-256.
   A release revision increases on update. Restore requires a new sequence
   explicitly naming the previous workload, with fresh authorization.
4. Signatures cover the exact versioned domain (including NUL) and JSON octets.
   The final 64 bytes are the Ed25519 signature. Authentication precedes
   deserialization, and the maximum envelope is 8192 bytes. Never reserialize
   a signed document for verification.
5. The host passes the enrolled identity, exact assignment, signed observation
   and trusted Unix seconds to `Identity::receive`. The commit port must
   reauthorize current tenant/device export rights, reject revoked assignments
   and persist the record idempotently by report digest in one transaction.
   Only successful commits get signed receipts. A lost receipt allows safe
   retry. Diagnostic spans carry no key, tenant, model, observation or URL.

## Local tensors and exceptional exports

The shared `inference::TensorSession` port accepts contiguous float32 inputs
and lets a consumer borrow the output during one call. Both shapes have
one to eight positive dimensions and at most 4,194,304 elements. The host
owns provider installation. The signed `tensorrt.f32.v1` ABI requires a GPU
and VRAM reservation. `onnx.f32.v1` uses CPU. The model pin and signed plan
identify the exact transformation. Keep the original assignment at intake
and resolve it by the report's digest reference to avoid repeated transfer.

Neither an assignment nor a receipt allows sensor export. Only after a
current operator policy decision may the director call `authorize_raw`
against an accepted device report, exact payload digest, channel, purpose
and deadline within the original export lease. The device independently
checks necessity, retention, one-time consumption and current rights.
Use authenticated transport, recheck authorization at intake, verify the
bytes against the permit and audit delivery separately. No raw bytes or
session buffers belong in observation records or telemetry.

## Qualification limits

Run `cargo test --locked -p vision-orchestration --test deployment` and
`cargo test --locked -p galadril-ontology --no-default-features --features parser --test semantic`.
The corresponding Bazel targets are `//platform/vision/orchestration:deployment_test`
and `//platform/ontology/rust:semantic_test`. Tests use ephemeral identities,
synthetic facts and a commit port. They do not operate an online fleet,
provide key custody, enforce live Gateway policy or prove a secure device clock.
The Ringil integration exercises repository delivery, caching, execution and
deferred return. This profile uses a separate director signature and a TUF
repository. Full Uptane conformance, including vehicle manifests and dual
repositories, is outside this profile.
