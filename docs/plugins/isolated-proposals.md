# Local Python proposal package

`//plugins:proposal_linux` builds a Linux OCI image for the existing stdio
proposal protocol. The image contains Python, the proposal SDK, the Utils mail
observation and Law dossier projections, and their bundled metadata. The
artifact runs with UID and GID 65532.

The qualification harness checks the OCI manifest, configuration, and layers
before import. It verifies the loaded Docker image configuration and root
filesystem, then starts the verified image ID in a read-only container with its
own network namespace and all Linux capabilities dropped. The harness passes
only the selected plugin allowlist and fixed launch arguments to the container.
It waits for the exact container and removes it by ID, including on timeout.

The test exercises the existing stdio frames, runs the packaged functions and
checks rejected artifact bindings, outbound routing, root filesystem writes,
and access to infrastructure mounts. Run it with the repository's isolated
Docker test executor.

```sh
bazel test --config=ci --config=ci-test --lockfile_mode=error \
  //plugins/tests:proposal_image_test //plugins/tests:proposal_worker_test
```

Production use requires an operator-approved OCI release and a Local host
adapter that enforces the confinement policy and confirms physical termination.
The tenant-scoped mail projection also requires the approved v2 host context.
