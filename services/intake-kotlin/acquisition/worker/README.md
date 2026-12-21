# Acquisition worker boundary

Run a separate worker per tenant and credential domain. The only public entry point loads
`/run/acquisition/profile.json` and `/run/acquisition/worker-key` together from the same
operator-managed, read-only generation. Each file must be regular, mode 0400 or 0440.
Kubernetes Secret projections may resolve to an in-mount generation. Never allow the
worker or an external caller to write or replace the mount. Rotate it by replacing the
worker. A failed initialization, unknown field or duplicate alias pair rejects the whole
configuration. Never mount Bronze signing keys in this role.

The Native entry point accepts only the seven snapshot drivers listed in
the [packaged worker test](../../runtime/acquisition/README.md). A single
unsupported profile prevents startup before the first Gateway request.
Use separate JVM workloads for other approved profiles.

The key contains exactly 32 raw bytes. The UTF-8 profile contains one worker slug, the
fixed authenticated Gateway origin and 1–32 profiles within 256 KiB. The following
shape is illustrative only. Provision the private Gateway origin and a matching
read-only selection through operator policy. Credential strings are empty for anonymous
reads. No file interpolation, secret lookup, URI template or dynamic class is accepted.
Use a canonical HTTPS origin with an explicit port for Gateway. The hostname
must meet the same [authority checks](../profile/Endpoint.java) as a source.
Literal IPv4 loopback permits HTTP only for isolated peers. No data profile
may address the Gateway host and port pair. This comparison checks configured
names. Pin DNS and network egress separately to prevent address substitution,
including aliases for the control endpoint and advertised broker addresses.

```json
{
  "worker": "weather-worker",
  "gateway": "https://gateway.example.org:8081",
  "profiles": [{
    "connection": "weather",
    "selection": "current",
    "driver": "http",
    "host": "weather.example.org",
    "port": 443,
    "path": "/snapshot",
    "timeoutMillis": 2000,
    "username": "",
    "credential": "",
    "maxBytes": 4096
  }]
}
```

The supervisor polls serially. Each poll invalidates the previous permit before
contacting Gateway. The worker admits the exact leased job at most once and only
within 45 seconds of poll start on the monotonic clock. This leaves 15 seconds of
the Gateway's 60-second lease at dispatch. Gateway still checks settlement because
the process can pause again during a read. Before dispatch the adapter also verifies
aliases, family and driver. Gateway may narrow the configured byte cap. Explicit dispatch keeps
class names and URLs out of caller control. The plugin adapter accepts only the
`plugin` driver and family, using a fixed HTTP snapshot from a vetted, isolated peer.
The deployment must restrict outbound traffic, including DNS and resolved destinations.

The supervisor passes the exact job object issued by the poll through Camel to
the reader and back to the control client. A successful capture must return the
same immutable observation that the local reader validated. A probe retains no
sample and cannot submit bytes. Each settlement attempt consumes the local
state before any network call, even if the reply is lost. A subsequent poll or
shutdown discards pending observations. These checks prevent accidental mixing
of sessions. Only Gateway can authenticate and admit an actual submission.

A returned sample cannot exceed the job quota. The adapter rejects verbatim copies of
the selected connection secret or the lease token. This check cannot prove the absence
of transformed or encoded secrets. Operators must use trusted read-only sources, restrict
credentials and never select confidential authentication fields as data. Raw mount buffers
and the client key copy are erased on release. Immutable JVM strings and library-managed
copies can remain in memory. Do not collect heap dumps or emit profiles in diagnostics.

Run `bazel test --config=ci --config=ci-test //services/intake-kotlin/acquisition/worker:all`
on BuildBuddy. The focused JVM tests cover synthetic mount permissions and generation
links, invalid assignments, quota checks, loopback HTTP and plugin capture,
reflected credential rejection and independent workers with identical aliases
and payloads. They do not authenticate a live provider, attest a plugin image,
run a Kubernetes rollout or qualify Gateway-to-Vision delivery.
