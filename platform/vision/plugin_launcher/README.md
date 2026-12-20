# Sealed native plugin launcher

Vision and Scribe send one correlated Start, Load, Execute and Destroy
transcript to the [execution service](../../../docs/src/architecture/isolated_execution.md).
Only the dedicated sealed slot needs this launcher and the approved OCI layout.
The launcher uses the [shared native crate](../../execution/native/src/lib.rs)
and replaces its own process with the verified static ELF. The slot owns
the child PID, waits for its exit and attests cleanup before another admission.
The Vision controller image contains no launcher.

An operator installs the following command as a fixed slot binding. Only the
supervisor expands the artifact and parent placeholders.

```text
/isolated_plugin --layout /artifacts --artifact-sha256 @ARTIFACT@ --parent-pid @PARENT@ -- <fixed plugin arguments>
```

The operator provisions a local OCI image layout. The Registry approval and
the controller's deployment configuration must agree on the lowercase SHA-256
of the OCI 1.1 manifest. The launcher verifies that exact manifest from
`blobs/sha256`, verifies the empty config and the single ELF layer, and checks
the ELF architecture and absence of an interpreter. It copies the verified
bytes to an executable anonymous file, seals them against replacement or
modification, and executes the sealed descriptor. A layout may contain more
than one approved artifact. The launcher selects the manifest by digest.

| OCI field | Value |
| --- | --- |
| Manifest media type | `application/vnd.oci.image.manifest.v1+json` |
| Manifest artifact type | `application/vnd.galadril.plugin.executable.v1` |
| Config media type | `application/vnd.oci.empty.v1+json`, with exactly `{}` |
| Sole layer media type | `application/vnd.galadril.plugin.elf.v1` |

The trusted executable must run unprivileged with its actual supervisor as parent.
The isolated program receives an empty environment and only the protocol
pipes. The launcher discards inherited descriptors and redirects stderr to
`/dev/null` before execution. Landlock ABI v3 and a mandatory seccomp filter
prevent filesystem access, sockets, and descendant processes. CPU, memory
and descriptor limits apply to the child. Kernel policy installation failure
ends the attempt before the artifact executes.

Run the slot in a private PID namespace. Only the trusted supervisor may
share the namespace with the executable. Linux may reset process
dumpability on exec. The launcher disables core dumps, and its policy
restricts the plugin's own process access.

This profile supports native static ELF programs built for Linux x86-64 or
AArch64. Linux x86-64 is the initial tested architecture. Interpreted or
dynamically linked proposal implementations require a separately qualified
runtime profile.

```sh
bazel test --config=ci --config=ci-test --lockfile_mode=error \
  --nocache_test_results //platform/vision/plugin_launcher:launcher_test
```
