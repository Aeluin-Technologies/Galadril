# Isolated proposal worker

Build the versioned wheel with
`uv build --wheel --no-sources platform/proposal_worker`. It includes the
four modules of Vision's local execution protocol. The image builder supplies
the approved plugin projection and the runtime dependencies. The generic
`//platform/proposal_worker:worker` has no business plugin in its runfiles.

Use `python -m galadril_proposal_worker` inside the isolated process. The
operator launcher authenticates the image and publication, imposes resource
limits, and supplies the profile, entrypoint, capability ID, version and both
digests. The process compares every invocation to those pins before importing
the proposal handler. An admitted result is a proposal only. The supervisor
and Gateway remain responsible for authorization and any durable effects.

The Python package dependency graph is for host conformance. Production
proposal images must contain only the execution subset of the runtime and
the selected proposal handlers. Exclude delegated clients, account adapters,
service workers and Ray. Verify the resulting image inventory before release.
