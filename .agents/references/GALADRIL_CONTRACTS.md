# Contract routing map
Reviewed against Galadril main `75c12e1efaa0346146b4b1599bd18f92df558e54`. This is a locator, not a second specification. Read current source and scoped AGENTS before acting.

| Concern | Start here | Verify |
|---|---|---|
| Engineering | `AGENTS.md`, `build/quality/README.md` | Bazel, ownership, strict typing, tests and gates |
| Source acquisition | [Runbook](../../services/intake-kotlin/ACQUISITION.md), [catalog](../../platform/ingestion/catalog/README.md), [Registry lifecycle](../../platform/registry/src/domain/acquisition/lifecycle.rs), [Gateway policy](../../services/gateway/src/domain/source_policy.rs), [worker](../../services/intake-kotlin/acquisition/worker/README.md) | Source generation, GOL pin, operator grants, lease, capture and qualification per reader |
| Bronze Intake | [Kotlin sequencing and Camel delivery](../../services/intake-kotlin/AGENTS.md), [shared Rust preparation](../../platform/ingestion/bronze/README.md), [Rust oracle](../../services/intake/MIGRATION.md) | Gateway admission, immutable publications, exact [MAC inputs](../../platform/ingestion/delivery/lib.rs), Vision admission and replay |
| UI | `front/AGENTS.md`, `front/DESIGN_SYSTEM.md`, `front/ui/README.md`, `front/dashboard/AGENTS.md` | Shared exports, charter, Nuxt, browser behavior |
| GOL | `docs/src/architecture/gol.md`, `gol_grammar.md`, `gol_semantics.md`, `gol-validation.md`, `gol-registry.md`, `gol-dashboard.md` (all under architecture) | Shared compiler, source and generation, projections |
| GOL authority | `docs/src/architecture/gol_security.md`, `gol_ifc.md`, `gol_ifc_validation.md`, `gol-runtime-effects.md` | Approved config, runtime admission, receipts and IFC |
| ESKG | `docs/src/architecture/eskg.md`, `platform/vision/` | Structural kinds, authorized graph references and evidence |
| Auth | `docs/src/architecture/authorization.md`, `zero_trust.md` | SpiceDB, Cedar, RLS, workload identity |
| Pipeline | `platform/pipeline/README.md`, `platform/vision/README.md`, `docs/src/architecture/pipeline_routing.md`, `vision_service.md` | Delivery, deployed pins, execution, handoffs |
| Retrieval | `docs/src/architecture/library_retrieval.md`, `retrieval_audit.md` | Evidence admission and invalidation |
| Extensions | `docs/src/architecture/capabilities.md`, `official_plugins.md` | Host ports and capability admission |
| ML | `machine-learning/README.md`, `machine-learning/galadril-inference/`, `machine-learning/scribe/`, `machine-learning/eru/` | Model and evidence contracts |
| Data | `database/README.md`, `database/tests/` | RLS, graph/vector persistence |

Resolve abbreviated filenames in the same architecture directory. Some are historical documents; verify existence, active code and contradictions before relying on them. Never use a planned architecture to assert current behavior. No source path is a storage credential or permission.

Verified baseline targets: `//front/dashboard:ontology_contract_test`, the `ontology-ui.spec.ts` cases in `//front/dashboard:ui_browser_test`, and `//tests/e2e:gol_lifecycle_test` (real services and Docker required); confirm existence before use. `//front/dashboard:ui_policy_test` and `//build/quality:check_test` exercise negative controls. Follow the actual gate docs; do not infer coverage from names.

Future decisions are recorded in [Carbon target](design/CARBON.md), [Dashboards](analytics/DASHBOARDS.md) and [Query execution](analytics/QUERY_EXECUTION.md); they are not current contracts.
