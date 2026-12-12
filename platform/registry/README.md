# Tenant embedding approvals

Registry grants no embedding access by default. To enable it, mount a read-only
operator file at `/etc/galadril/embedding-profiles.json` in Registry and set
`GALADRIL_EMBEDDING_PROFILES_FILE` to that path. The file is read on startup.
Invalid configuration stops startup. A missing setting, an unlisted tenant or
a deleted tenant yields no approved spaces. The Gateway credential is required
for the `ListEmbeddingProfiles` RPC. Gateway still checks caller permissions.

The following valid manifest grants no access. Replace each empty array with
the complete profiles approved for that tenant. The file supports up to 1 MiB,
1,024 distinct tenant IDs and 16 distinct spaces per tenant.

```json
{"version":1,"tenants":[{"tenant_id":"example","profiles":[]}]}
```

## Issuing a profile

1. Independently verify the exact model revision and immutable execution
   assets, including preprocessing and tokenizer assets. Capture the effective
   parameters and instructions from the trusted execution adapter. Review both
   directions even when they use the same checkpoint.
2. Use the [pipeline contract](../pipeline/src/galadril_pipeline/embedding_profiles.py)
   to derive each encoder with `Encoder.observe` and the complete space with
   `EmbeddingProfile.create`. Export with `model_dump(mode="json")`. The
   [cross-language fixture](../pipeline/tests/fixtures/embedding_profile.json)
   illustrates the wire format with synthetic identities reserved for tests.
3. Approve a pair only when its query and index encoders were trained or
   qualified for the same space, including the selected metric and modalities.
   Keep the manifest outside plugin write access. A valid hash proves content
   identity and cannot grant approval on its own.

Version 1 uses lowercase SHA-256 over compact UTF-8 JSON with recursively
sorted keys, literal Unicode and no floating-point numbers. Each execution
digest omits its own `execution_id`. The space digest omits `space_id` and
includes both complete encoders with their execution digests. Normalization
is L2. Supported metrics are `cosine` and `l2`.

## Rotation and revocation

For a planned migration, provision the new execution assets, add their space
alongside the previous one, restart Registry replicas with the same manifest,
then reindex and check coverage before retiring the old space. For emergency
revocation, remove the space and drain replicas holding the old approval.
Remove tenant approvals before reusing a deleted tenant ID. A change to a
revision, artifact, instruction, parameter, dimension or metric changes the
space. Never relabel historical vectors or reuse a cache for a different space.
