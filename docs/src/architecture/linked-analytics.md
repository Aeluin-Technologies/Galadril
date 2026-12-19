# Analytical execution

[Linked analytics](../studio/linked-analytics.md) is a projection of admitted
Galadril evidence. Studio owns interactions and bounded materialization.
Registry owns the versioned definition. Gateway resolves every object under
the active principal and verifies GOL releases. Vision executes only when the
user submits a control through the existing pipeline ingress.

## Request lifecycle

1. Studio parses a version 1 definition or instantiates an approved plugin
   template. A template declares source kinds, columns, fields, measures,
   views and the supported widget kinds. It has no installation, object IDs,
   run IDs, saved state or executable renderer. See the [plugin API](galadril_plugin_api.md).
2. The GraphQL adapter accepts JSON strings over the existing authenticated
   endpoint. The principal, tenant and authorization facts come from the request
   context. The same Registry domain parser checks the definition at Gateway
   entry and persistence. It rejects extra keys, unknown versions and operators,
   duplicate aliases, broken references and invalid unit or grain combinations.
3. Gateway asks the existing GOL host for each source. It checks installation
   and endpoint access for instances, time and identity completeness for ESKG,
   event lineage for reports, and signed analysis release for Amarth. It fails
   the whole snapshot on a denied column or source. Projected types, source
   revisions and generation pins constrain combinations. Functional join keys
   must be unique. Two GOL references must target compatible symbols.
4. The response carries the source revision, symbol, generation, scalar types,
   aligned observation IDs and the selected columns. Large integers and numeric
   observations travel as decimal strings. The source fingerprint covers the
   tenant, selector, projected data and provenance coordinates. The combined
   fingerprint covers source pins, row counts and declared fields. Changing a
   widget or filtering a pivot does not change observation identity.
5. The client validates the snapshot, constructs sparse row and column prefixes
   and aggregates each base observation directly into its applicable cells.
   Semijoins restrict scope before aggregation. Separate accumulators describe
   the current set, comparison set and highlight counts. Drill-through retains
   source ordinals and drill-across traverses declared links. A disconnected
   source cannot be selected as a related record.
6. In-flight reads share a promise only inside the current session. A new
   gesture supersedes the pending widget batch. The browser yields between
   queries after an 8 ms slice. The synchronous work of an individual pivot
   remains bounded by its axis, cell and visit limits. Unmounting and access
   invalidation abort pending fetches and clear result and drill references.
   Gateway futures stay attached to the request with a timeout and bounded
   concurrency. No row cache is shared between users.

## API and revisions

| GraphQL field | Arguments | Result |
| --- | --- | --- |
| `analyticalSnapshot` | `definition`, optional `known` map of source ID to fingerprint | Combined `snapshot` and changed `sources`. Every source is read again even when its payload is omitted. |
| `analyticalScope` | `definition`, `snapshot`, `selection` | Staging `inputs` after a fresh read and bounds check. No command is dispatched. |
| `analyticalDashboards` | Optional `after` and `limit` | Up to 20 authorized summaries and an opaque continuation cursor. A page may be empty after live admission. |
| `analyticalDashboard` | `id`, optional `revision` and `known` | Definition, ownership flag, sharing, revision and parent. Stale selections are removed and signalled by `stale`. Passing `known` returns the `dashboard` and its admitted `projection` together. Use `{}` encoded as a string to open a dashboard in one read. |
| `saveAnalyticalDashboard` | `id`, `definition`, `shared`, optional `expected` | Mutation returning the stored revision. Omit `expected` for creation. A stale owner update reports `CONFLICT`. |

For a scope, send the selection as a JSON-encoded array. For example,
`[{"source":"scan","indices":[0],"fields":["region=key","reading=value","tick"]}]`.
A returned `analytical` input embeds the validated stored selector, source
fingerprint, positions and target mappings. The host resolves the original
projection using the worker's admission, retains its dependencies and compares
the complete normalized projection with a fresh analytical read before
selecting positions. Replay follows the signed original manifest. A fingerprint
alone is never sufficient for access. Causal rows are read-only.

The Registry proxies and the Kubernetes AuthorizationPolicy allow only
the three exact analytical RPC paths on the Gateway route. The local
loopback proxy uses the same path list. Registry checks the dedicated
Gateway credential on every RPC, scopes storage by tenant and uses the
existing revision store and optimistic commit. Each dashboard head has its own
random revision. Historical lookup resolves the tenant snapshot through the
owner-controlled history index. Both the current head and the requested
revision must be visible. Unsharing therefore closes prior shared links.
The catalog holds up to 1,024 dashboards and 8 MiB including the history
index. This path inherits the configured backing store's retention guarantees.

## Privacy and reproducibility

A user must be entitled to every contributing row, property, membership
and projected related object before seeing any aggregate. There is no
aggregate-only privilege. A small cell, an alternate slice or a subtraction
can therefore describe only observations the caller can already inspect.
This policy does not provide differential privacy or anonymize deliberately
shared text. A wider aggregate-only product would require a separate release
and query history policy. Dashboards never turn a viewer into the owner's
principal. Revision links, object IDs, pins, filters and plugin approval grant
no read or transfer rights.

Each authorization check applies at request time. Already delivered values
can remain on a screen until invalidation, refresh or navigation. An explicit
refresh reopens saved definitions before requesting deltas. A saved state
contains snapshot-scoped positions. A stale state cannot be restored by
applying its positions to newly ordered observations. Preserve the underlying
source releases and evidence when a calculation must be reproducible later.

## Engine choice

The bottleneck for small projections includes the live authorization path.
The existing GraphQL endpoint already carries signed, bounded row projections.
For this workload we retained a typed browser engine with exact arithmetic,
a bounded dependency-aware query cache and local brushing. No extra service
or deployment dependency is needed.

- [Apache DataFusion's TableProvider](https://docs.rs/datafusion/latest/datafusion/datasource/trait.TableProvider.html)
  supports projection and predicate pushdown. A provider for this system would
  have to preserve live GOL admission even for filter-only columns and
  aggregations. A server-side columnar plan is worth revisiting if authorized
  projections outgrow the row budgets. User SQL and direct table scans are
  outside the present interface.
- [Arrow columnar format and IPC](https://arrow.apache.org/docs/format/Columnar.html)
  could reduce repeated field names on larger responses. It would also require
  encoding and decoding the current row releases and mapping exact numbers,
  nulls and repeated reference values. The current delta protocol skips
  unchanged projections altogether.
- [Mosaic Core](https://idl.uw.edu/mosaic/core/) coordinates selections and
  queries across clients. Its standard DuckDB connectors would add a separate
  data execution path. Studio instead links typed predicates over already
  authorized projections and reuses Carbon and its existing chart components.

This is an architectural comparison. The following measurements concern the
implemented path only.

## Verification

Run the repository's BuildBuddy configuration. The focused tests are
`//platform/registry:registry_test`, `//platform/registry:grpc_security_test`,
`//services/gateway:gateway_test`, `//front/dashboard:analytics_test`,
`//front/dashboard:analytics_visual_test`,
`//front/dashboard:analytical_context_test` and
`//front/dashboard:ui_browser_test --test_arg=analytics-ui.spec.ts`.
The last target exercises browser interactions with controlled network
responses. Live Docker coverage is separate.

| Interservice target under `//tests/e2e` | Evidence |
| --- | --- |
| `plugin_instances_test` | Approved Prism template, real GOL role IDs, denial after endpoint revocation |
| `pipeline_lifecycle_test` | Signed event and state projections, incomplete set, foreign principal and tenant |
| `discovery_test` | Deployed detector, revision conflict, real Studio filtering in Chromium, scope transfer and revocation |
| `partition_forecast_test` | CPU forecast, eight points and two quantiles from a signed report. Requires network access for weights and data |
| `pipeline_assistant_test` | Amarth summary and outsider denial |

The [Amarth scenario](https://app.buildbuddy.io/invocation/967ffacc-2e27-4328-8fb1-200a69c6e192)
compared the projection to the signed analysis before checking the outsider
denial. The [ESKG and forecast tests](https://app.buildbuddy.io/invocation/2bad57f0-90ac-4630-bba5-8e381d4d7a9c)
completed in 678 and 398 seconds inside their respective test runners,
including application startup. The forecast used the annual sunspot series
from statsmodels 0.14.4, held out 2001 through 2008 and checked every point
and both quantiles against the signed report. Mean absolute error was 11.89
for the CPU forecast and 72.79 for persistence. This is one historical series.
The analytical projection runs no forecast itself.

The [remote benchmark](https://app.buildbuddy.io/invocation/f64b42d6-393f-44b5-9641-efa91399e277)
ran `//front/dashboard:analytics_benchmark_test` on Linux x64 and Node 26.5.1.
This target passed. An unrelated remote transfer failed during that invocation.
The [eleven-target retry](https://app.buildbuddy.io/invocation/17550fb1-21cb-439e-93f4-a77b003ea0bc)
passed, reusing the benchmark result. Three warm-up iterations preceded 50
samples in a single process. A deterministic 30,206-byte, 512-row projection
had eight regions, 64 sites and eight ticks. Four measures produced 2,628
cells including rollups. Each sample checked the total and the object identity
of the cached query.

| Operation in milliseconds | Mean | Median | P95 | P99 |
| --- | ---: | ---: | ---: | ---: |
| Parse and validate projection | 1.63 | 1.34 | 3.65 | 4.04 |
| Materialize a new pivot | 7.90 | 6.50 | 19.22 | 20.57 |
| Read an unchanged pivot | 0.078 | 0.046 | 0.249 | 0.284 |

Throughput was 104 complete iterations per second, including assertions.
Process RSS was 99.1 MiB after warm-up and 176.8 MiB at the end, with a
176.8 MiB peak. This includes the runtime and garbage collection. It does
not measure retained bytes per pivot or predict browser heap size.

These timings exclude transport, authorization, DOM and chart rendering. P99
is the largest observation with this sample size.

The [deployed discovery scenario](https://app.buildbuddy.io/invocation/e35b1e6c-895c-4187-b3b8-cdb74220979a)
measured 59.27 ms for the first two-row GraphQL projection and 58.53 ms
for an unchanged response, including admission. These are single samples.
The unchanged response omitted the rows. No latency improvement is inferred.
An authenticated Chromium session filtered the signed findings and reopened
the saved dashboard. Exploration left the execution count unchanged. A
subsequent explicit request admitted one of the two observations. Withdrawal
of the original grant removed direct and derived observations from the
available evidence and hid the dashboard. The proxy and route contract tests
passed in the same invocation.
