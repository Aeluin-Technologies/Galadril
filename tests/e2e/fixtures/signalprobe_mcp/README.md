# Live Signalprobe MCP qualification

`test_pengolo_signalprobe_mcp.py` exercises a fresh Pengolo generation through
Gateway, Registry, Scribe and the separately deployed Signalprobe tool. The
controlled model requires Scribe to advertise the named MCP tool. It returns
the actual tool output as the answer. Signalprobe computes a scalar word count
and uses the shared `GatewayVerifier` against the real private Gateway endpoint.

## Composition inputs

- Build `:provider_linux` and `:model_linux` with the locked Linux toolchain.
  The Compose fixture verifies the provider manifest bytes against the digest
  in the OCI index. `:catalog` can also export the exact packaged tool schemas
  and route inputs for a supplied provider manifest digest. Registry receives
  the approval before any test request.
- Mount only `descriptor/plugin.json` and `descriptor/inspect.md` read-only under
  `/site-packages/galadril_plugins/signalprobe` in Scribe. Use the Registry-only
  MCP manifest binding, with no executable plugin code in Scribe. The Skill
  selects the exact MCP identity by prerequisite.
- Give Registry the generated read-only executable capability catalog. Give
  Scribe the generated route JSON in `SCRIBE_REGISTERED_MCP_ROUTES`. Configure
  the `signalprobe` default model alias for `/v1` on the controlled model service.
  Enable `PENGOLO_REGISTRY_MCP_ENABLED=true` only in this test Gateway.
- Resolve `signalprobe-mcp` to the actual fixture HTTPS workload at port `8443`.
  The fixture CA signs one certificate for that hostname. The fixture copies
  Scribe's locked `certifi` package and appends the public CA to its existing
  bundle. Only the provider receives its private key. Supply the
  provider's `SIGNALPROBE_ISSUER`, `SIGNALPROBE_JWKS_URL`,
  `SIGNALPROBE_AUDIENCE`, `SIGNALPROBE_GATEWAY_TOOLS_URL`,
  `SIGNALPROBE_TLS_CERTIFICATE` and `SIGNALPROBE_TLS_KEY`. The audience and exact
  route are `https://signalprobe-mcp:8443/signalprobe/mcp`. Reach Gateway's
  `/internal/chat/tools` through the fixture's private service route. If that
  route uses HTTPS, configure `SIGNALPROBE_GATEWAY_CA` for its trust root.

The scenario checks that the installed metadata grants no tenant authority
before activation. An administrator activates the exact release, and a fresh
project-free request selects its private specialist. The same selection fails
inside a private project and for an actor without the specialist grant. Once
revoked, new requests and specialist creation fail while the prior authorized
result remains readable. The opt-in Bazel target is
`//tests/e2e:pengolo_signalprobe_mcp_smoke`. The fixture unit tests and the
live Compose result are separate evidence.
