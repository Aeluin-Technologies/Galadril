# Studio product demonstration

The demo is a separate Nuxt application inside the Studio workspace. Its routes
are served only by the demo entry point. Production Studio keeps its own routes,
authentication, service connections and build inputs.

From `front/dashboard`, run `pnpm exec nuxt dev demo --host 127.0.0.1 --port 3102`.
From the repository root, run `bazel test //front/dashboard:studio_demo_browser_test`
with the same Playwright browser configuration used by the Studio browser tests.

The Meridian Supply scenario uses deterministic frontend fixtures. The common
company data supplies the site and product identifiers and monthly sales.
Selections and provisional edits stay in the demo. Fixture reviews, publication
states and inference results do not authorize or execute production operations.

## Phase tracking

| Phase                  | Demo route                          | Demo interaction                                   | Future service dependency                        |
| ---------------------- | ----------------------------------- | -------------------------------------------------- | ------------------------------------------------ |
| Registry               | `/build/registry`                   | Unified catalogue, authoring, review and impact    | Registry operations across resource kinds        |
| Dashboards             | `/analyze/dashboards`               | Consultation, builder, declaration and revisions   | Authorized dashboard definitions and publication |
| Object Explorer        | `/explore/objects`                  | Objects, relationships, provenance and collections | Authorized ESKG projections                      |
| Linked analysis        | `/analyze/analytics`                | Shared selection across map, chart and pivot       | Query execution and authorized context           |
| Sources and operations | `/explore/sources`, `/operate/runs` | Acquisition, lineage and execution detail          | Connector lifecycle and execution telemetry      |
| Plugin Manager         | `/build/plugins`                    | Capability catalogue and permission preview        | Authorized extension catalogue                   |
| Inference              | `/analyze/inference`                | Forecast and evaluation examples                   | Model catalogue and authorized inference results |
| Labs                   | `/analyze/labs`                     | Causal, scenario and optimization review           | Validated analytical and optimization results    |

## Visual references

- Attached images 1 and 4 guide catalog search, filter rails and rectangular tiles.
- Images 2, 3 and 5 guide dense dashboards, configuration and contextual panels.
- Images 6–8 guide entity lists, graph exploration, timelines and object details.
- Image 9 guides execution timelines and aligned spans.
- Image 10 guides scenario comparison next to a causal graph.

The shell follows [Carbon Global Header](https://carbondesignsystem.com/building-blocks/core/patterns/global-header/).
Playwright captures the Studio routes inside the demo shell. Find the images
in the browser target’s `test.outputs` directory under `studio-demo-results`.
The suite exercises 24 workflows and audits 27 routes on desktop and mobile.
The dashboard workflow captures the consultation and construction views and
verifies keyboard selection of the Carbon mode tabs.

## Reference index

| Area                           | Official references                                                                                                                                                                                                                                                                                                                                  |
| ------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Registry                       | [Zed Git](https://zed.dev/docs/git), [Graphite review](https://graphite.com/docs/review-pull-requests), [Palantir Global Branching](https://www.palantir.com/docs/foundry/global-branching)                                                                                                                                                          |
| Dashboards and linked analysis | [Palantir Workshop dashboards](https://www.palantir.com/docs/foundry/quiver/dashboards-workshop), [Grafana dashboards](https://grafana.com/docs/grafana/latest/visualizations/dashboards/build-dashboards/create-dashboard/), [H3](https://h3geo.org/docs/core-library/overview/)                                                                    |
| Object Explorer                | [Palantir Object Explorer](https://www.palantir.com/docs/foundry/object-explorer/getting-started), [Neo4j Bloom](https://neo4j.com/docs/bloom-user-guide/current/bloom-visual-tour/bloom-scene-interactions/)                                                                                                                                        |
| Sources and operations         | [OpenMetadata data discovery](https://docs.open-metadata.org/v1.12.x/how-to-guides/data-discovery/details), [Kestra executions](https://kestra.io/docs/ui/executions)                                                                                                                                                                                |
| Plugins                        | [Carbon clickable tiles](https://carbondesignsystem.com/building-blocks/core/components/tile/accessibility/#non-interactive-and-interactive-tiles), [VS Code extensions](https://code.visualstudio.com/docs/configure/extensions/extension-marketplace#browse-for-extensions), [n8n node types](https://docs.n8n.io/integrations/builtin/node-types) |
| Inference and labs             | [Palantir forecasting](https://www.palantir.com/docs/foundry/model-studio/trainers-timeseries-forecasting), [Vertex scenarios](https://www.palantir.com/docs/foundry/vertex/scenarios-getting-started), [Carbon ComboChart](https://charts.carbondesignsystem.com/api/interfaces/combochartoptions)                                                  |
