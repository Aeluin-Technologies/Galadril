# Galadril frontend

The dashboard is a Nuxt application in `dashboard/`. Bazel provides its tests
and OCI image targets; `front/BUILD.bazel` exposes dashboard image aliases.

Read [AGENTS.md](AGENTS.md) before changing frontend code and
[dashboard/AGENTS.md](dashboard/AGENTS.md) for dashboard-specific conventions.
The [visual charter](DESIGN_SYSTEM.md) defines the shared visual and interaction
contract. The [internal UI package](ui/README.md) documents its API
boundary and migration sequence.

`@galadril/ui` provides shared Vue components, semantic tokens, a Tailwind 3 preset
and a Nuxt module. The pnpm workspace and lockfile live here in `front/`.
The dashboard's existing button and modal adapters delegate to the package.

Install with `pnpm --dir front install --frozen-lockfile` from the repository root.
Run `pnpm --dir front/ui dev` for the standalone example at `http://127.0.0.1:3101`.

For interactive dashboard development, use `pnpm dev` from `dashboard/`.
Use Bazel for automated verification, including `bazel test //...` from the
repository root. Follow the dashboard instructions for validation limitations.

## Plugin instance pages

A release can declare a `business_context` beside its frontend `entries`.
Studio adds a records panel to every routed `page` of that active release.
The [Prism fixture](../tests/e2e/fixtures/prism/galadril_plugins/prism/plugin.json)
shows a root, a relation and a document-enabled context. The same renderer
handles both entities and relations. The plugin supplies no JavaScript,
storage addresses or document URLs.

Enter the workspace UUID that was used to grant access, select a declared
symbol and choose **Load records**. **Generate ID** only creates a new local
workspace identifier. Keep that ID if it will be used to configure grants.
A new record needs an explicitly authorized record UUID in that workspace.
An existing record carries a revision precondition. After a conflict, cancel
and reload the page of records before editing again.

Studio uses `pluginContext` to resolve the current schema, search by exact
field value and fetch a bounded context on demand. **Load records** starts
from the first page. **Next page** uses the last admitted ID. Integer inputs
are decimal strings, lists and named values use JSON, and roles take
comma-separated record UUIDs. Linked documents take 32-character lowercase
hexadecimal Library IDs. Their badges come from the returned instance or
context. The Library independently authorizes each download.

**Save record** submits the full active replacement to
`commitPluginInstance` with the exact definition pin. Changing an asserted
field or removing its source drops the corresponding assertion. Retirement,
migration and [vault operations](../docs/src/architecture/plugin-vault.md)
use separate host contracts. Never enter private vault values in record
fields. Studio keeps the projections and edits in component memory, outside
Apollo and browser storage. Deactivation, changed scope and denied access
clear protected content.

The `//front/dashboard:extension_ui_test` tests cover the declaration,
projection boundaries and editing. The `approved instance page` scenario in
`//front/dashboard:ui_browser_test` uses intercepted GraphQL responses to
exercise the Studio workflow independently of Gateway policy integration.
