# Linked analytics

Open **Linked analytics** from Studio navigation or from the [Dashboard Builder](dashboard-builder.md).
Choose **New dashboard**, open an installed template, or open a saved revision.
A dashboard reads projections under your current identity. Navigating, filtering
or opening a report does not schedule an inference.

## Build a view

1. Under **Sources**, choose a source, enter the identifiers and select properties.
   Each source has one grain, the unit represented by a row. Use distinct sources for
   irregular observations, forecast ticks and findings. For a pipeline, specify the
   deployed pipeline and block, then use **Find signed results** to pick a run.
2. Choose the value type, label and unit for each dimension or measure input.
   Choose **UTC milliseconds** only for an epoch value. Keep a year or a generic
   sequence tick as an integer. Assign a semantic identifier to align equivalent
   fields across sources.
3. Under **Measures and links**, define aggregation, role, hierarchies and
   relationships. **Widgets** controls axes, measures, width, group and interaction.
   The **Definition** tab edits the same versioned contract. **Apply configuration**
   checks access and live types. A failed projection clears the affected workspace.
4. Save a private revision. A tenant administrator with sharing permission can
   share it with the organization. Share a link under **Data, revisions and sharing**.
   A recipient must be able to read each underlying source including related objects.
   Readers can save their own copy. Only the owner can advance the original head.
   A conflicting save retains the editor's draft for copying.

### A runnable definition

Replace the three pipeline coordinates below with a published discovery step
and a run containing findings. Paste this into **Definition**. The first chart
counts findings by key. The second view exposes the signed values at their
original grain. A static empty result is never substituted for missing evidence.

```json
{
  "version": 1,
  "title": "Finding review",
  "group": "review",
  "sources": [{
    "id": "scan", "label": "Signed scan", "grain": "finding",
    "input": {
      "kind": "pipeline", "pipeline": "your_pipeline", "step": "your_step",
      "run": "your_run_id",
      "fields": ["key=@finding.key", "tick=@observed_ms", "value=@finding.value"]
    }
  }],
  "fields": [
    {"id":"key","source":"scan","label":"Key","kind":"text","semantic":"finding"},
    {"id":"tick","source":"scan","label":"Time","kind":"timestamp"},
    {"id":"value","source":"scan","label":"Estimate","kind":"decimal"}
  ],
  "measures": [
    {"id":"n","source":"scan","label":"Findings","op":"count","field":"key","role":"discovery"},
    {"id":"mean","source":"scan","label":"Mean estimate","op":"mean","field":"value","role":"discovery"}
  ],
  "widgets": [
    {"id":"keys","kind":"chart","title":"By key","rows":["key"],"columns":[],"measures":["n"]},
    {"id":"by_time","kind":"pivot","title":"Evidence","rows":["key"],"columns":["tick"],"measures":["mean"]}
  ]
}
```

| Source | Required input in addition to `kind` and `fields` | Selectors |
| --- | --- | --- |
| `instances` | `installation` with `capability_id`, `version`, `revision`, `workspace_id`, plus `ids` | Properties, `@id`, `@role.name` for relation endpoints |
| `events` | Event `ids`, `start_ms`, `end_ms` | Signed properties, `@event_ms`, `@id` |
| `history` | Entity `ids`, `start_ms`, `end_ms` | Signed state properties, `@event_ms`, `@id` |
| `pipeline` | `pipeline`, `step`, `run` | Aggregate key, `forecast`, `forecast.q0.1`, `@tick`, `@observed_ms`, `@finding.key`, `@finding.value`, `@finding.evidence.<key>` |
| `causal` | Entity `ids` | Amarth summary fields such as `observation_count`, `causal_links` or detailed `@estimate.effect_size`, `@estimate.p_value`, `@estimate.q_value` |

Time windows include the start and exclude the end. All sources can pin
`symbol` and `revision`. Pipeline revision pins the published pipeline.
The other sources pin the GOL source revision. An alias such as `tick=@tick`
creates the global field ID `tick`. Aliases must be unique across sources.
A reference uses the relation type and a role uses `many: true`. An Amarth
summary and individual estimates require separate sources to avoid multiplying
the summary. Source availability depends on current GOL and data release policy.

## Explore and compare

- Pick a slicer value, select a cell, brush a chart or select marks on a graph
  or map. The map uses latitude and longitude in WGS84. The graph takes two
  endpoint dimensions. Visuals also provide keyboard selection and underlying
  values. A chart orders categories, including ticks, at equal spacing.
- Use **Filter** to restrict observations or **Highlight** to keep context.
  **Independent** disables incoming selections for a widget. An **Inference scope**
  constrains the next explicit request. **Compare** builds a separate baseline.
  Saving a selection creates a static set of records or a dynamic set based on
  matching single-valued criteria.
- For a hierarchy, list levels from coarse to fine. Drill into a member and roll
  up using the view controls. Open **Underlying records** for the contributing
  observations and **Explore related records** to follow a declared link.
- Open a second saved dashboard in the same workspace. Matching nonempty
  synchronization groups and a unique compatible semantic field are required
  for both directions. Only values in the receiving projection can propagate.
  Static row positions stay local. Disconnect or clear both boards to reset.
- To overlay series, give each source a compatible x dimension with the same
  semantic ID. Assign roles `observed`, `forecast`, `lower`, `upper`, `discovery`
  or `causal` to measures. Keep units consistent. Uncertainty bands require
  an unambiguous point and bounds per source, unit and coordinate. Aggregating
  quantiles does not yield a valid uncertainty interval for a sum.

## Start a calculation

After you select a scope, choose **Run inference**, confirm the source and
record count, and map aliases to model inputs with `target=alias`. Choose the
deployed pipeline, partitioned block and a control file name that matches its
ingress pattern. Submit once. Studio stages only signed-source coordinates,
a fingerprint, ordinals and field names. The receiving runtime resolves them
again and enforces the block's input schema, authority and information flow.
All projected fields must be eligible for transfer, even if the mapping uses
only a subset. Remove ineligible fields from the source first. Amarth
results support exploration only.

Choose a deployed detector for an investigation with its published follow-up
policy. After receiving a partitioned result, use **Run or refine now** to
replay it and select a split, merge or keep decision. The replay opens the
original pinned input. A changed input or withdrawn grant prevents reuse.
An interrupted status poll does not cancel an already submitted pipeline.

## Semantics and operating limits

Counts include all observations. Distinct counts ignore nulls. Sum, mean,
median, minimum and maximum operate on non-null numeric observations.
A ratio divides sums over the rows with both operands present and compatible
units. A zero denominator yields an unavailable cell. A count uses `count`,
a ratio uses `1`, and the other measures inherit the input unit. Authors
declare the unit and grain. There is no implicit unit conversion. Use
`nonAdditive` to require particular grouping dimensions for a valid result.

Subtotals aggregate original observations. Multiple role memberships contribute
once to each matching member and once to the total. Only one multivalued
dimension can expand a pivot. A functional join checks the uniqueness of its
target and requires a unique path. One-to-one links also check the source.
Many-to-many links propagate filters through semi-joins and never duplicate facts.
The engine uses exact rational arithmetic on the supplied decimal strings.
Recurring decimals display 18 places with half-even rounding. Source floating
point precision cannot be recovered.

| Boundary | Limit |
| --- | --- |
| Definition | 128 KiB, 8 sources, 96 fields, 32 measures, 24 widgets, 12 hierarchies and 12 links |
| Source | 64 requested IDs, 32 columns, 512 rows, 1 MiB. Event and history reads admit at most 64 observations |
| Gateway | 2 MiB of projections, 3 concurrent sources per request, 4 requests per tenant, 16 per process, 30 seconds |
| Pivot | 8 levels on each axis, 8,192 prefixes per axis, 32,768 sparse cells, bounded row visits and 32 cached queries per board |
| Saved state | 32 selections and 16 collections with exact source pins. No embedded row values |

The visible workspace refreshes every minute when idle. **Refresh** also runs
on demand. A refresh rechecks access and transfers only changed projections.
Unchanged projection objects keep eligible aggregates and drill references.
Static positions expire when evidence changes. Dynamic collections and their
active comparisons reevaluate in a live session, even after an empty result.
Range bounds stay in memory. A saved revision encodes only the matching
positions. Reopening it reconstructs the set of observed values within the
range, without recovering its original bounds. Reopening an outdated
revision discards its stale selections
and displays a warning. A dashboard revision records a specification and pins.
Input data stays in the source systems. Previously viewed information cannot be recalled
from a recipient.

See [execution and verification](../architecture/linked-analytics.md) for the
authorization boundary, protocol and measured costs.
