# Galadril developer skills — v2

## Available skills

| Skill | Invoke when | Do not invoke for | Status |
|---|---|---|---|
| [`galadril-ai-evaluation`](skills/galadril-ai-evaluation/SKILL.md) | Use for Scribe RAG, Eru extraction, inference models, embeddings, ranking, identity resolution, causal ML, forecasting or agent/tool evaluation. | Infrastructure-only wiring | Updated |
| [`galadril-analytics`](skills/galadril-analytics/SKILL.md) | Use for GOL-bound analytical queries, aggregation, TCD, DataFusion/Arrow evaluation, H3, shared query execution and inference separation. | Pure visualization or routine database tuning | New |
| [`galadril-code-quality`](skills/galadril-code-quality/SKILL.md) | Use for CRAP, Dryer duplication, Mutator, test adequacy and structural risk in Rust, Kotlin, Python, TypeScript or Vue; verify language support. | Semantic PR review without structural metrics | Updated |
| [`galadril-code-review`](skills/galadril-code-review/SKILL.md) | Use for independent semantic review of Galadril diffs, PRs or commits, regressions, contract violations and test gaps; optional Alibaba OCR delegation. | CRAP analysis alone; implementation | New |
| [`galadril-context-audit`](skills/galadril-context-audit/SKILL.md) | Use before unfamiliar Galadril architecture or cross-service analysis to trace entry points, invariants, dependencies and change impact; discovery only. | Vulnerability triage or implementation | Updated |
| [`galadril-dashboard-engineering`](skills/galadril-dashboard-engineering/SKILL.md) | Use for custom dashboards, linked widgets, shared analytical context, TCD/pivot, dashboards as code and Registry-bound view definitions. | Standalone chart styling or unrelated API work | New |
| [`galadril-data-visualization`](skills/galadril-data-visualization/SKILL.md) | Use for Carbon Charts, Vega-Lite, ECharts, maps/H3, graph visualizations, uncertainty, axes, palettes, tooltips and visualization accessibility. | Query execution or dashboard layout alone | New |
| [`galadril-design-engineering`](skills/galadril-design-engineering/SKILL.md) | Use to design or refine Studio interactions, product UX, micro-details, motion, prototypes and productivity; follow the active charter. | Independent review, generic backend work | New |
| [`galadril-design-system`](skills/galadril-design-system/SKILL.md) | Use for shared Studio components, tokens, the active charter and scoped Carbon migration. | Unrelated backend or visual critique only | New |
| [`galadril-distributed-pipelines`](skills/galadril-distributed-pipelines/SKILL.md) | Use for Vision, Registry pipeline revisions, Kafka/Redpanda delivery, FastStream, Ray, routing, retries, replay and distributed compute. | Pure local transformations | Updated |
| [`galadril-engineering`](skills/galadril-engineering/SKILL.md) | Use for nontrivial Galadril implementation, refactoring or engineering infrastructure; discover existing solutions, preserve contracts and verify changes. | Read-only questions or trivial edits | Updated |
| [`galadril-frontend-engineering`](skills/galadril-frontend-engineering/SKILL.md) | Use for Vue 3, Nuxt, Tailwind, TypeScript, shared UI boundaries, Web Components adapters, lifecycle and browser integration. | Backend changes or design-only critique | New |
| [`galadril-observability`](skills/galadril-observability/SKILL.md) | Use when adding or reviewing OTLP logs, metrics, traces, SLOs, Weaver contracts or diagnostic signals across backend, Vision, analytics and frontend. | Direct profiling or live incident response | Updated |
| [`galadril-ontology`](skills/galadril-ontology/SKILL.md) | Use for GOL source, compilation, Registry publication, authorized projections, ESKG references, semantic imports and pipeline bindings; not generic SQL tuning. | Unrelated database optimization | Updated |
| [`galadril-performance`](skills/galadril-performance/SKILL.md) | Use for measured latency, throughput, memory, allocations, concurrency, frontend responsiveness, analytics and Ray resource optimization. | Speculative optimization or telemetry-only work | Updated |
| [`galadril-plugin-engineering`](skills/galadril-plugin-engineering/SKILL.md) | Use when adding or modifying Galadril plugins, capability discovery, MCP tools, plugin GOL packages, pipeline steps or frontend contributions. | Routine feature code unrelated to extensions | New |
| [`galadril-property-tests`](skills/galadril-property-tests/SKILL.md) | Use for parsers, codecs, graph constraints, state machines, semantic invariants and metamorphic or differential tests with generated counterexamples. | Browser E2E, general fuzz campaigns or benchmarks | Updated |
| [`galadril-registry-experience`](skills/galadril-registry-experience/SKILL.md) | Use for Registry workspaces, GOL editors, branches, changes, revisions, semantic diffs, publication and dependency review in Studio. | Backend semantic compiler changes without UX | New |
| [`galadril-security`](skills/galadril-security/SKILL.md) | Use for tenant isolation, auth, SpiceDB/Cedar, RLS, GOL IFC, analytical access, plugins/MCP, and deferred effects or security reviews. | Routine lint or unrelated bug fixes | Updated |
| [`galadril-skill-governance`](skills/galadril-skill-governance/SKILL.md) | Use to author, update, audit, evaluate or consolidate Galadril developer skills and approved design preferences; never silently rewrite rules. | Routine coding or autonomous rules mutation | New |
| [`galadril-ui-review`](skills/galadril-ui-review/SKILL.md) | Use for independent UI critique, browser QA, accessibility, responsive behavior, adversarial fixtures, motion review and visual regressions. | Implementation without review or source-only backend | New |

## Composition and authority
Root and scoped `AGENTS.md`, approved architectural/design contracts and actual source remain authoritative. Skills are conditional workflows; not runtime Scribe tools. Prefer one lead workflow and one specialist when sufficient. When a contract conflict is found, report it and resolve in its owning authority rather than silently overriding it. The [active frontend charter](../front/DESIGN_SYSTEM.md) governs Studio. See the [Carbon migration reference](references/design/CARBON.md) for an explicitly scoped migration. Future analytical/Registry workflows are proposals until contracts exist.

| Example | Lead | Specialist when needed |
|---|---|---|
| [Kotlin Intake](../services/intake-kotlin/AGENTS.md) readers and Bronze bindings | engineering | code-quality or property-tests |
| [Source acquisition](../services/intake-kotlin/ACQUISITION.md) leases and reconciliation | distributed-pipelines | security |
| Plugin source definitions and adapter approval | plugin-engineering | security |
| Studio source configuration | frontend-engineering | ontology |
| Intake delivery MAC and Vision admission | security | distributed-pipelines |
| Camel Quarkus delivery semantics | distributed-pipelines | security or plugin-engineering |
| JVM throughput or GC investigation | performance | observability |
| New shared Carbon control | design-system | frontend-engineering |
| Tooltip, interaction or prototype | design-engineering | frontend-engineering |
| Independent visual audit | ui-review | design-system |
| GOL editor, changes or review | registry-experience | ontology |
| GOL compiler/publication | ontology | property-tests |
| Linked dashboard | dashboard-engineering | data-visualization |
| Forecast chart | data-visualization | ai-evaluation |
| Query execution | analytics | security or performance |
| PR review | code-review | domain specialist |
| Plugin change | plugin-engineering | security |

Do not merge, push, deploy, delete worktrees, access production secrets, install dependencies, configure external tools or transmit private code without authority. No global installation or background hooks. See [contract map](references/GALADRIL_CONTRACTS.md), [upstream sources](references/UPSTREAM_SOURCES.md), [evaluation protocol](references/engineering/SKILL_EVALUATION.md). Project routing is documented in [root](../AGENTS.md), [frontend](../front/AGENTS.md) and [dashboard](../front/dashboard/AGENTS.md) instructions. Codex discovers the skill entrypoints under `.agents/skills/`.

This is an overlay: the unchanged baseline `references/ENGINEERING.md`, `CONCURRENCY.md`, `QUALITY_ANALYSIS.md` are included byte-for-byte; preserve newer local versions if any. Do not delete the existing `.agents` directory. Run the package validator and inspect the diff before integration.
