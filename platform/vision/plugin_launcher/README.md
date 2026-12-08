# Isolated Local plugin executable

This Linux launcher replaces its own process with the single native ELF in an
operator-approved OCI artifact. Vision Local owns the child relationship and
reaps that same PID. A successful protocol response provides application
readiness. The operating system provides termination evidence.

```text
isolated-plugin --layout /run/vision-plugin-layout --artifact-sha256 <hex> \
  --parent-pid <Vision PID> -- <operator-defined plugin arguments>
```

The opt-in test image `//platform/vision/rust:plugin_local_amd64` installs
the trusted launcher as `/usr/local/bin/isolated-plugin`. It reuses the
native Vision controller and leaves test artifacts in a separate layout.
Vision Local supplies an empty environment to the launcher.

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

The trusted executable must run unprivileged with an actual Vision parent.
The isolated program receives an empty environment and only the protocol
pipes. The launcher discards inherited descriptors and redirects stderr to
`/dev/null` before execution. Landlock ABI v3 and a mandatory seccomp filter
prevent filesystem access, sockets, and descendant processes. CPU, memory
and descriptor limits apply to the child. Kernel policy installation failure
ends the attempt before the artifact executes.

Run Vision in a private PID namespace or equivalent workload boundary. Its
same-UID peers with ptrace access must be trusted. Linux may reset process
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
