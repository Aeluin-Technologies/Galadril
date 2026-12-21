# Secret memory in Gateway and Rust service adapters

## Scope and ownership

The security boundary is the allocation owned by the application. An owner
wipes its current storage on ordinary return, propagated error, unwind and
future cancellation when the future is dropped. A borrowed view does not
extend ownership. A move of a heap handle can preserve an allocation, while
moving an inline array can leave historical copies. No guarantee covers
abort, forced termination, compiler temporaries, registers, snapshots or
an attacker already able to read live process memory.

Use [secrecy](https://docs.rs/secrecy/0.10.3/src/secrecy/lib.rs.html)
for redacted credential fields. Use its re-export of
[Zeroizing](https://docs.rs/zeroize/1.9.1/zeroize/struct.Zeroizing.html)
for mutable work buffers. Zeroizing alone permits formatting and cloning.
Never include a buffer, parser error containing input, DSN or credential in
an event, span, panic or error chain. Sensitive header flags are hints for
HTTP tooling. They cannot erase transport copies.

## Vault lifecycle

1. Gateway loads the key configuration into a guarded string. The JSON
   visitor borrows Base64 text where possible and decodes each key directly
   into a boxed 32-byte secret. Invalid encodings and invalid lengths drop
   the protected destination. JSON escape processing can allocate parser
   scratch. The original process environment persists independently.
2. The keyring retains raw keys for the lifetime of the service. Writes use
   the configured active ID. Keep old IDs while migrating existing records,
   verify migration before retiring an ID, and replace the process to load
   the new configuration. Retiring a key makes unmigrated rows unreadable.
   Dropping the last owner wipes retained raw keys on orderly shutdown.
3. For each envelope, expand the selected key for the operation. The
   persisted layout remains a 12-byte nonce, AES-256-GCM ciphertext and a
   16-byte tag with the existing associated data. Sealing reserves all three
   regions before copying plaintext. Only successful ciphertext escapes the
   guard. Opening guards the allocation before checking the nonce, verifies
   in place and wipes the unused suffix before shortening the vector.
4. UTF-8 conversion transfers the same allocation. On failure the error
   returns its bytes for explicit wiping. PrivateText has no implicit Clone,
   Debug or Serialize. The service retains the guarded result through audit
   commit and final access checks. Returning earlier would risk disclosure
   after revocation. Failed checks drop the result. Pseudonymization keeps
   decoded material guarded and limits raw key retention to HMAC setup.
5. The owner endpoint limits streamed bodies to 32 KiB. Growing the buffer
   moves data into another guard and wipes the previous allocation. Unique
   input frames are wiped on consumption. Shared frames remain outside
   application control. Parsing finishes before asynchronous execution.
   Response serialization reserves for JSON escaping. The last reference
   to the [Bytes owner](https://docs.rs/bytes/latest/bytes/struct.Bytes.html#method.from_owner)
   releases the guarded response. TLS, proxies and clients can make copies.

## Other audited boundaries

| Boundary | Protected storage | Residual exposure |
| --- | --- | --- |
| Pengolo | Document key, serialized profile, decrypted envelope, successfully parsed profile values, signature text | Incomplete map deserialization, caller inputs, authorized GraphQL strings and rendered documents |
| Gateway startup and extensions | Database password, DSN, SpiceDB and S3 credentials, extension key reads and installation encoding intermediates | Configuration parser, SDK, SQL driver, header storage and serializer scratch |
| GOL and Registry | Channel key read buffers, received key arrays in covered callers, connector input chunks and accumulated YAML, sensitive metadata | Returned inline arrays, config-rs values, runtime signing state |
| Vision and tracker | Key file buffers and overflow checks in covered readers, Vision hex encoding and database credentials | HTTP header bytes, SQL driver and process environment |
| Intake Rust binding | S3 credential fields and startup ownership | AWS credential provider and configuration parser |

The pinned [ring AEAD](https://docs.rs/ring/0.17.14/ring/aead/struct.LessSafeKey.html)
and [HMAC](https://docs.rs/ring/0.17.14/src/ring/hmac.rs.html) interfaces
provide no public guarantee that expanded schedules or intermediate states
are erased. Limiting their lifetime cannot prove erasure. Some signing
channels need a live key for the service lifetime. Per-operation AES setup
adds work whose latency has not been benchmarked. No new cipher, key
derivation, persisted format or unsafe memory access is introduced.

## Deployment and verification

On Linux Gateway sets and verifies
[PR_SET_DUMPABLE](https://man7.org/linux/man-pages/man2/PR_SET_DUMPABLE.2const.html)
before loading service configuration and fails startup on error. Recheck
this policy if adding credential transitions that reset dumpability.
Other processes and platforms need separate deployment controls. Restrict
debugging privileges and crash collectors, disable [core dumps](https://man7.org/linux/man-pages/man5/core.5.html)
and disable swap or use encrypted swap on the host. No pages are pinned.
Process-wide [memory locking](https://man7.org/linux/man-pages/man2/mlock.2.html)
could exhaust the locked-memory budget or block future allocations.

Run the Gateway, Registry (service and platform), Vision (library and worker
configuration), tracker, shared Bronze and Intake binding tests on BuildBuddy
with the CI Clippy configuration. Review the [acquisition worker](../intake/acquisition/worker/README.md)
separately for managed-memory limits. The tests exercise exact and malformed key sizes,
rotation, authenticated context, tampering, an independent empty-message
wire vector, allocation reuse, UTF-8 errors, HTTP limits and escaping,
sensitive metadata and redacted diagnostics. These are observable contracts.
Tests never inspect freed memory and cannot demonstrate absence of all
historical copies. Review new allocations and await points explicitly.
