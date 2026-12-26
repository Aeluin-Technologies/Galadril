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

## Uploading and following files

Use **Quick search or actions** → **Upload a document or image** to select a
published pipeline source or your personal library. Registry supplies the
destination, revision, accepted extensions, media types, required metadata and
effects. Studio shows the required fields for the chosen destination. Each
value applies to the whole selection. Choose a separate batch for different
metadata. Gateway binds the actor and tenant and checks the published revision
again. A projection is only a picker hint.

**Upload to pipeline** on the main pipeline page shows the exact published
revision, even if an unpublished draft exists. On a plugin page the same
action shows only authorized sources for the matching capability and version.
Both refresh the catalog when opened. Source fields `ingestion`,
`ingestion_block` and `secondary_ingestion` survive graph and plugin edits
without becoming free-form model parameters. Secondary attachments remain
outside the general picker.

In **Library**, project views, Pengolo and plugin record editors, the active
workspace determines the scope. Choose files with the keyboard or drop several
files onto that workspace. A temporary conversation keeps its own session.
A plugin record receives admitted Library IDs only. Cancelling a record edit
keeps already admitted Library documents. Each conversation accepts up to
eight attachments. Documents in a private processing context are further
restricted to UTF-8 text or CSV up to 65,536 bytes, or PDF up to 16 MiB.

Open **Transfers** while using Studio to inspect individual files. It stays
available during client-side navigation. Studio limits work to two concurrent
files and keeps at most 32 entries. It deletes local transfer state on logout,
identity changes and access invalidation. The queue lives in the current tab.
Reloading or closing the page loses pending retries. Check Library or the
pipeline's results before submitting a fresh batch after a reload.

| Display | Evidence |
| --- | --- |
| Transferring | Byte progress when the browser reports it. A same-origin PUT omits session cookies and only reports completion. |
| Transferred · Verifying file | The PUT finished. Admission remains unconfirmed. |
| Verified and admitted | Gateway confirmed the admission or recovered the same receipt. |
| Admitted · Processing | An authorized Library snapshot reports indexing underway. |
| Indexed | Library confirms the document is ready for retrieval. |
| Processed | The partition report matches the submitted request and revision. |

**Cancel** aborts an active PUT and requests cleanup of a known reservation.
A lost reservation response leaves cleanup to the server's expiry mechanism.
Once verification begins, the control no longer offers cancellation.
**Retry** reuses the declaration identity, asks for a fresh signature after
an interrupted PUT, and skips retransmission when the PUT already succeeded.
A retry starts a new PUT from the first byte if necessary. Only Gateway can
confirm that an existing staged object matches the declaration. A reservation
marked `reserved` permits a PUT. The client resumes `verifying`, `promoting`
and `admitted` reservations via completion alone.

Studio checks filenames, extensions, media types and size before reservation.
Hidden names starting with a dot are invalid in all scopes. Explicit quota,
destination and access refusals have distinct messages. An unclassified
Gateway refusal asks the user to check access and requirements. Retry is
available on interrupted transfers or unresolved verification. The UI never
displays internal error details or signed storage locations.

The application queue in [upload.ts](dashboard/app/services/upload.ts)
depends on reservation, admission and discard functions. [ingestion.ts](dashboard/app/services/ingestion.ts)
and [libraryTransfer.ts](dashboard/app/services/libraryTransfer.ts) implement
those functions. The [browser transport](dashboard/app/services/uploadTransport.ts)
requires an immutable PUT, the exact declared content type and SHA-256 header.
For raw uploads it also compares the URL path with the encoded staging key.
The Pinia store retains presentation data only. Keep signed
URLs, object keys, checksums, document contents and transfer capabilities out of
browser storage, navigation parameters and telemetry. Scenario replay stays
on Gateway and uses the caller's target name.

Studio sends PUT requests only to `/staging/` on its own origin by default.
The ingress must forward that path to the dedicated staging bucket. To use
a separate storage host, set `NUXT_PUBLIC_UPLOAD_STORAGE_ORIGIN` to its exact
HTTPS origin, for example `https://objects.example.org`, without a trailing
slash, path or wildcard. Configure Gateway's public S3 endpoint to match.
The storage host must accept browser CORS preflights and PUTs from Studio
with all signed headers, without cookies. It must **never redirect**.
Cross-origin byte progress uses XMLHttpRequest, which follows redirects before
the client can verify the response URL. Restrict browser CSP `connect-src`
at the deployment boundary to required origins including the storage host
and Studio's WebSocket origin. The dashboard's broader HTTPS default alone
does not enforce this restriction.

Run `//front/dashboard:upload_test` for transfer lifecycle contracts and
`//front/dashboard:ui_browser_test` for the keyboard, drop, retry,
cancellation, access invalidation and accessibility checks.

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

### Certified conclusions in a plugin workspace

A published rule program can use one authorized entity as its observation
partition. For example, an entity with a String field named `observations`
and a program `Paths` deriving `Reach` from `Edge` can carry the following
field value.

```json
[{"predicate":"Edge","arguments":["A","B"],"refuted":false}]
```

Select **Related records** on the entity and **Check a conclusion**.
Enter `Paths`, `Reach` and `A, B` in the three fields. **Evaluate** sends only
the query selector and record identity via `pluginContext`. Gateway reads
the authorized observations. A successful response distinguishes support,
refutation, both and neither at the displayed revision. A denied, malformed
or stale response clears the projection. No proof grants access.

**Recheck saved proof** asks Gateway to verify the current proof again.
To correct a premise, edit the same record, save the next revision, then
reopen **Related records** and **Check a conclusion**. **Update from
revision** requests incremental evaluation of the same tuple. **Evaluate**
always requests a fresh computation. The old conclusion is never reused as
the answer for the new revision. Context and filter changes can discard
the pending update. The handle is scoped to the current workspace in memory
and disappears on navigation away, access invalidation or a page reload.
The browser checks envelope shape, revision and exact replay equality.
Gateway and GOL verify the certificate and independently readmit access.

The `certified knowledge` browser scenario exercises this interaction with
intercepted GraphQL responses. It provides UI evidence only.
