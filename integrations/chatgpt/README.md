# Galadril for ChatGPT

The standalone client connects to the Galadril workspace MCP resource.
It ships the Galadril icon, workspace discovery instructions and the same
LaTeX skill served by the public MCP SDK. Specialist skills come from the
authorized deployment at runtime. Building either archive needs no installed
business plugin, service process, account credentials or server connection.

## Build from the repository root

```sh
uv run --package galadril-chatgpt galadril-chatgpt /tmp/galadril-hosted.zip
uv run --package galadril-chatgpt galadril-chatgpt /tmp/galadril-portable.zip --portable
```

The default build links the existing hosted Galadril app. To select a different
registered app, pass `--chatgpt-app-id` followed by its `asdk_app_…` or
`plugin_asdk_app_…` identifier. Hosted builds include both client manifests
and matching MCP configuration. Portable builds omit the hosted binding and
native manifests. Neither command installs or publishes anything externally.

Use `//integrations/chatgpt:package_plugin` for the Bazel CLI and
`//integrations/chatgpt:package_test` to validate manifests, archive contents,
OAuth scope, app selection, reproducibility and rejection of invalid input.

## Access and discovery

The only initial scope is `workspace:use`. The app uses the public OAuth
client and the exact HTTPS resource declared in [mcp.json](src/galadril_chatgpt/client_plugin/mcp.json).
The connected host handles additional consent for individual operations.
Each call still requires current server-side authorization.

For an integration check, connect to the [MCP service](../../services/mcp/README.md)
and inspect the advertised tools and skills with a read-only account. Repeat
with a different set of providers. The same ZIP should expose only those
operations available to the connection. ZIP tests alone cannot establish
the deployed catalog, user grants or hosted app installation.
