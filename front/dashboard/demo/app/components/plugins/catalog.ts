import { company } from "../../data/company.ts";

export type PluginId = "law" | "utils" | "signal-analytics";

const capabilityKinds = {
  ontology: "GOL resource",
  connector: "Connector",
  step: "Pipeline step",
  model: "Inference model",
  mcp: "MCP tool",
  skill: "Skill",
  widget: "Widget",
  view: "Studio contribution",
};

type CapabilityKind = keyof typeof capabilityKinds;
type PluginStatus = "deployed" | "available";
export type FixtureRole = "reviewer" | "maintainer";
type FixtureAction = "inspect" | "configure";

type ContributionRoute =
  | "/build/registry"
  | `/build/registry?resource=${typeof company.salesPipelineId}`
  | "/explore/sources"
  | "/explore/objects"
  | "/explore/objects?object=atlas-supply&view=evidence&document=supplier-addendum"
  | `/analyze/dashboards/${typeof company.salesDashboardId}`
  | "/analyze/analytics";

export interface PluginCapability {
  readonly id: string;
  readonly name: string;
  readonly kind: CapabilityKind;
  readonly description: string;
  readonly target?: ContributionRoute;
}

export interface DemoPlugin {
  readonly id: PluginId;
  readonly name: string;
  readonly publisher: string;
  readonly version: string;
  readonly status: PluginStatus;
  readonly compatibility: string;
  readonly description: string;
  readonly dependencies: readonly PluginId[];
  readonly capabilities: readonly PluginCapability[];
}

export { capabilityKinds };

/** Read-only metadata for the fictitious Studio workspace. */
export const pluginCatalog: readonly DemoPlugin[] = [
  {
    id: "law",
    name: "Law",
    publisher: "Galadril",
    version: "0.3.0",
    status: "deployed",
    compatibility: "Capability contract v1",
    description:
      "Review legal research, document evidence and public-law case resources in one workspace.",
    dependencies: [],
    capabilities: [
      {
        id: "law.administratif",
        name: "Administrative law",
        kind: "ontology",
        description:
          "GOL package for administrative case files and their evidence.",
        target: "/build/registry",
      },
      {
        id: "law.mcp.research",
        name: "LibreJustice research",
        kind: "mcp",
        description:
          "Discover the legal research contribution for authorized reference collections.",
      },
      {
        id: "law.skill.jurisprudence",
        name: "Case-law research",
        kind: "skill",
        description:
          "Guides source verification and references for legal research workflows.",
      },
      {
        id: "law.algorithm.dossier",
        name: "Case file review",
        kind: "step",
        description:
          "Review the inputs and expected results of case file preparation.",
      },
      {
        id: "demo.law.view.supplier-evidence",
        name: "Supplier contract review",
        kind: "view",
        description:
          "Inspect the restricted evidence record for Atlas Supply’s contract addendum.",
        target:
          "/explore/objects?object=atlas-supply&view=evidence&document=supplier-addendum",
      },
    ],
  },
  {
    id: "utils",
    name: "Utils",
    publisher: "Galadril",
    version: "1.0.0",
    status: "deployed",
    compatibility: "Capability contract v1",
    description:
      "Bring mail and supporting documents into a traceable collection.",
    dependencies: [],
    capabilities: [
      {
        id: "communication.mail",
        name: "Mail evidence",
        kind: "ontology",
        description:
          "GOL package for correspondence used as document evidence.",
        target: "/build/registry",
      },
      {
        id: "utils.input.email",
        name: "Mail intake",
        kind: "connector",
        description:
          "Inspect the expected metadata for mail ingestion and review.",
        target: "/explore/sources",
      },
      {
        id: "demo.utils.view.documents",
        name: "Document evidence",
        kind: "view",
        description:
          "A possible entry point into object evidence and document provenance.",
        target: "/explore/objects",
      },
    ],
  },
  {
    id: "signal-analytics",
    name: "Signal Analytics",
    publisher: "Synthetic example",
    version: "0.1.0-demo",
    status: "available",
    compatibility: "Demonstration build",
    description:
      "Explore a proposed analytics extension for sales, inventory and logistics.",
    dependencies: ["utils"],
    capabilities: [
      {
        id: "demo.signal-analytics.model.forecast",
        name: "Sales forecast",
        kind: "model",
        description:
          "Displays precomputed demand projections and uncertainty bands.",
      },
      {
        id: "demo.signal-analytics.step.sales",
        name: "Sales normalization",
        kind: "step",
        description:
          "Declares the inputs needed to standardize orders across sites.",
        target: `/build/registry?resource=${company.salesPipelineId}`,
      },
      {
        id: "demo.signal-analytics.widget.revenue",
        name: "Revenue breakdown",
        kind: "widget",
        description:
          "Shows revenue by product and site in the dashboard builder.",
        target: `/analyze/dashboards/${company.salesDashboardId}`,
      },
      {
        id: "demo.signal-analytics.view.pivot",
        name: "Sales analysis",
        kind: "view",
        description:
          "Opens a linked pivot and other sales views on common sample data.",
        target: "/analyze/analytics",
      },
    ],
  },
];

interface PluginFilters {
  readonly search?: string;
  readonly kind?: CapabilityKind;
  readonly status?: PluginStatus;
}

/** Match a plugin and its contribution metadata within the selected filters. */
export const filterPlugins = ({
  search,
  kind,
  status,
}: PluginFilters): readonly DemoPlugin[] => {
  const query = search?.trim().toLowerCase();
  return pluginCatalog.filter((plugin) => {
    if (status && plugin.status !== status) return false;

    const capabilities = plugin.capabilities.filter(
      (capability) => !kind || capability.kind === kind,
    );
    if (!capabilities.length) return false;

    return (
      !query ||
      [plugin.id, plugin.name, plugin.description, plugin.publisher].some(
        (value) => value.toLowerCase().includes(query),
      ) ||
      capabilities.some((capability) =>
        [capability.id, capability.name, capability.description].some((value) =>
          value.toLowerCase().includes(query),
        ),
      )
    );
  });
};

/** Describe only the current demo profile's access to local catalog controls. */
export const getFixtureAccess = (
  role: FixtureRole,
  action: FixtureAction,
): boolean => action === "inspect" || role === "maintainer";

export const pluginStatusLabels: Record<PluginStatus, string> = {
  deployed: "Deployed in demo",
  available: "Available in demo",
};
