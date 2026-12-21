# Bronze consumer deployment

The [Compose service](streaming.yaml) and [Kubernetes Deployment](../kubernetes/intake.yaml)
run one Linux Intake process. The default JVM image covers amd64 and arm64
and supports the broader set of acquisition readers. The Native image is
for qualified amd64 workloads. Pin `kubernetes.io/arch: amd64` when selecting
it on a mixed cluster. Both use the image entrypoint without arguments. Keep the
[acquisition worker](../kubernetes/acquisition/README.md) separate and disabled
unless independently provisioned. The worker never consumes Bronze offsets.

Use an approved digest of `ghcr.io/aeluin-technologies/galadril-intake-jvm`
or `ghcr.io/aeluin-technologies/galadril-intake-native` in
`GALADRIL_INTAKE_IMAGE` or a Kustomize image replacement for the existing
Deployment. Replace the sample tags before rollout. Do not add a second
service for the other image. The initial limits of two CPUs and 1536 MiB
include the Rust binding and private scratch volumes. Measure the actual
working set under representative input before setting capacity.

## Provision before startup

1. Follow the [admission runbook](../../docs/src/architecture/secure_uploads.md)
   for workload keys, schema versions, Gateway, Registry and Vision. Make the
   two distinct raw 32-byte key files readable only by the intended consumers.
   Never mount the handoff issuer key in Intake. Bind mounts must exist before
   Compose starts. Keep trust material out of environment values.
2. Provide the [scoped connector file](intake.yaml) with read-only access
   to promoted objects. The checked-in credentials and plaintext endpoints
   are for disposable development. Set `GALADRIL_INTAKE_CONNECTORS_PATH`
   independently of the general connector path. **The generated dev profile
   reuses the RustFS administrator credentials.** Use this default only on
   a disposable installation. For every other installation provision a
   dedicated identity limited to reading approved promoted objects. Verify
   the storage policy separately, including denied writes and staging reads.

   For the dev CLI, import an environment file setting
   `GALADRIL_INTAKE_CONNECTORS_PATH` to an absolute, non-symlinked file
   outside `.local/dev`. Preserve the exact Compose settings and replace
   both S3 credentials. No unrelated connectors are accepted. Use mode 0400
   or 0600 and the invoking non-root UID (65532 for a root invocation).
   The CLI preserves this path across regeneration and rechecks the file.
   Raw Compose runs as 65532:65532 by default. Allow the same Intake UID
   to read both workload keys and check Gateway and Vision access separately
   after every change.
3. In Kubernetes, provision only the same three sections (Registry, Kafka
   and S3) as `connectors.yaml` in Secret `intake-connectors`. Use the
   [cluster endpoints](../kubernetes/connectors.yaml) and approved credentials.
   Keep the existing Ambient identity `galadril/intake`, permit path and
   Registry grants. Verify the projected Secrets with GID 65532. Restrict
   network access to the configured peers and use an isolated broker.
4. Precreate `s3-notification` and every approved Registry route's output
   topic with the existing partition counts, replication and retention.
   Disable broker topic auto-creation and restrict Intake to the relevant
   group, input, approved outputs and idempotent writes. The local Compose
   [one-shot job](notification-topic.yaml) uses
   [rpk topic create](https://docs.redpanda.com/current/reference/rpk/rpk-topic/rpk-topic-create/)
   only for the fixed input before the S3 relay starts. Provision dynamic
   routes separately before enabling admissions. The local development broker
   provides no evidence of production ACL or transport enforcement.
5. Keep the root filesystem read-only. Require non-executable `/tmp` and a
   separate private 4 MiB memory mount at `/run/intake-runtime` for executable
   Snappy mappings, with `nosuid,nodev`, mode 0700 and the process UID and GID.
   Kubernetes `emptyDir` isolates the mount per Pod but cannot express mode
   or mount options. Verify those controls at the node before activation.
   Recreate the Pod to discard files retained across container restarts.

## Cutover and recovery

**Production rollout is on hold.** Complete the [current path qualification](../../services/intake/MIGRATION.md#evidence-required-before-a-production-switch)
before starting the [ownership transfer](../../services/intake/MIGRATION.md).
Pause new admissions and acquisition, drain notifications and reconcile
outstanding permits, publications and leases. Record each committed partition
offset, group membership and broker log bounds. Stop the old process and
confirm no members remain before replacing the image. Keep the exact
`galadril-pipeline` group, broker, topic, object versions, Registry revisions,
Gateway journal and Vision deduplication state. Stop the rollout on any
missing or out-of-range offset, group mismatch or ambiguous ownership.
The consumer can replay from earliest without a valid offset. Never reset
offsets, delete journals or rotate keys to resolve a failed switch.

After replacement, use `rpk group describe galadril-pipeline` on the intended
broker to verify one stable member, all input partitions assigned and offset
continuity. A running Pod and the binding protocol probe do not establish
readiness. There is no HTTP listener. Verify an authorized canary through
Gateway, broker acknowledgment, offset advancement and authenticated Vision
effects before reopening admissions. Check OTLP for dependency failures and
consumer lag. On failure stop the process, preserve the evidence, repair the
dependency and restart one approved image. A replay can repeat a sent prefix.
