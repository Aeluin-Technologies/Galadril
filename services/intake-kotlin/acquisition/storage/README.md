# Storage snapshots

The worker calls `Storage.read` once per leased read or probe. The operator binds a
tenant and selection to one endpoint and a network egress policy. The adapters never
acknowledge or mutate remote objects. Byte limits apply before the observation enters
the shared capture path. Empty content is absent. Identical bytes produce the same
content digest, including across reads of different transport types.

| Catalog ID | Operator profile | Supported contract |
| --- | --- | --- |
| `aws2-s3` | Object authority and exact path, empty username and credential | Anonymous HTTPS GET of a public S3-compatible object via the shared Web adapter. Loopback HTTP is for isolated fixtures. Use virtual-hosted addressing or include both bucket and key in the path. |
| `sql` | PostgreSQL server, path `/database`, login and password | A single read-only SELECT on `acquisition.snapshots(selection text, content bytea)`. The assignment selection is a bound parameter. Exactly one non-null row may match. No matches means absent. |
| `sftp` | SSH server, absolute regular file path, login and credential | The credential contains the 68-character Base64 public key blob from an OpenSSH Ed25519 host key, a colon and the password. Verify the key through a separate trusted channel before mounting. Rotate the mount when the key changes. |

The storage drivers run inside the worker's Camel route. They use a single GET,
a fixed statement via [pgJDBC](https://jdbc.postgresql.org/documentation/use/)
and one file read via [JSch](https://github.com/mwiede/jsch). They do not load a
user-authored route, query, connection string or directory consumer. These are JVM
bindings. No native-image, cloud-account, signed S3, presigned URL, listing, CDC,
shell, private SSH identity or remote cleanup support is claimed.

Use a separate read-only PostgreSQL role restricted to the tenant's relation,
with no broad grants. Configure [TLS hostname verification](https://jdbc.postgresql.org/documentation/ssl/)
with the worker's JSSE trust anchors. The adapter requires SCRAM-SHA-256 and uses
the Java TLS factory to avoid implicit PostgreSQL client certificates and keys.
For SFTP, use a dedicated read-only chroot with immutable, atomically published
objects. Canonical path, size and modification time checks cannot guarantee isolation
from concurrent replacement with identical metadata. Timeouts bound transport
operations, with PostgreSQL timeouts rounded up to seconds. They do not establish
a whole-job deadline. Enforce egress, resource limits and lease expiry separately.

## Verification

Run `bazel test //services/intake-kotlin/acquisition/storage:all` on a Docker-capable
BuildBuddy runner. The HTTP fixture simulates an object endpoint and checks the
method, path, absence of authorization and exact bytes. The encrypted integration
test starts digest-pinned PostgreSQL and SFTP containers with disposable accounts,
a temporary trust store and ephemeral host keys. It exercises missing and oversized
items, duplicate rows, TLS trust rejection, authentication, host pinning, symlinks,
proxy isolation and byte identity. No external storage account is required.
