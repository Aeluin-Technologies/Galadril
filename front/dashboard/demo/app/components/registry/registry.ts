import { company } from "../../data/company.ts";
import type { GolSourceFile } from "../../../../app/types/ontology.ts";
import type { Definition } from "../../../../app/utils/pipeline.ts";

export type RegistryKind = "Ontology" | "Pipeline" | "Dashboard";
export type ReviewState =
  | "draft"
  | "pending"
  | "accepted"
  | "conflict"
  | "validated"
  | "published"
  | "deployed";
export type ReviewAction = "approve" | "validate" | "publish" | "deploy";

export interface RegistryResource {
  id: string;
  name: string;
  kind: RegistryKind;
  owner: string;
  revision: string;
  summary: string;
  dependencies: readonly string[];
}

export interface RegistryChange {
  id: string;
  name: string;
  branch: string;
  state: ReviewState;
  from: string;
  to: string;
  submitted: string;
  description: string;
  resources: readonly string[];
}

/** A local projection of demo resources identified across the Studio workspaces. */
export const registryResources: readonly RegistryResource[] = [
  {
    id: "sales",
    name: "Sales ontology",
    kind: "Ontology",
    owner: "Data modeling",
    revision: "ont-024",
    summary: "Defines the orders, products and sites used by sales reports.",
    dependencies: [],
  },
  {
    id: company.salesPipelineId,
    name: "Sales ingestion",
    kind: "Pipeline",
    owner: "Data operations",
    revision: "pipe-037",
    summary: "Normalizes imported orders before writing the sales records.",
    dependencies: ["sales"],
  },
  {
    id: company.salesDashboardId,
    name: "Sales overview",
    kind: "Dashboard",
    owner: "Commercial analytics",
    revision: "dash-012",
    summary: `Reviews sales and quality signals across ${company.sites.map(({ name }) => name).join(", ")}.`,
    dependencies: ["sales", company.salesPipelineId],
  },
];

export const registryChanges: readonly RegistryChange[] = [
  {
    id: "sales-quality",
    name: "Track order provenance across sales",
    branch: "sales/provenance",
    state: "conflict",
    from: "r024",
    to: "r027",
    submitted: "2026-11-18",
    description:
      "Require imported orders to preserve their source. A concurrent change removed the legacy source field.",
    resources: ["sales", company.salesPipelineId, company.salesDashboardId],
  },
  {
    id: "sales-label",
    name: "Clarify the sales dashboard label",
    branch: "sales/readability",
    state: "draft",
    from: "r024",
    to: "r025",
    submitted: "2026-11-16",
    description:
      "Rename the revenue widget and keep the order total unchanged.",
    resources: [company.salesDashboardId],
  },
  {
    id: "sales-ingestion-routing",
    name: "Send rejected orders to inspection",
    branch: "sales/routing",
    state: "pending",
    from: "r024",
    to: "r026",
    submitted: "2026-11-17",
    description:
      "Add a retained rejection destination to make ingestion failures reviewable.",
    resources: [company.salesPipelineId],
  },
];

export const reviewLabels: Record<ReviewState, string> = {
  draft: "Draft",
  pending: "Awaiting review",
  accepted: "Review approved",
  conflict: "Conflict",
  validated: "Validated",
  published: "Published",
  deployed: "Deployed",
};

/** Reject transitions that would skip review, publication or deployment in this session. */
export const transitionReview = (
  state: ReviewState,
  action: ReviewAction,
): ReviewState => {
  if (action === "approve" && state === "pending") return "accepted";
  if (action === "validate" && (state === "draft" || state === "accepted"))
    return "validated";
  if (action === "publish" && state === "validated") return "published";
  if (action === "deploy" && state === "published") return "deployed";
  return state;
};

export const baseGol: GolSourceFile = {
  path: "sales.gol",
  text: `ontology commerce version "1.0.0" {
  entity Sale {
    key id: u64;
    field site: String;
    field product: String;
    field revenueCents: u64;
    field legacySource: String;
  }
}
`,
};

export const changedGol: GolSourceFile = {
  ...baseGol,
  text: baseGol.text.replace("legacySource: String", "sourceReference: String"),
};

export const basePipeline: Definition = {
  name: "Sales ingestion",
  version: 1,
  sources: [
    {
      id: company.salesSourceId,
      topic: "sales-import",
      match_pattern: "*.csv",
      schema_path: "sales.gol",
      parser: "csv",
    },
  ],
  pipeline: [
    {
      step: "normalize",
      type: "filter",
      input_from: [company.salesSourceId],
    },
    { step: "sales-warehouse", type: "sink", input_from: ["normalize"] },
    { step: "legacy-review", type: "sink", input_from: ["normalize"] },
  ],
  editor: {
    positions: {
      [company.salesSourceId]: { x: 0, y: 120 },
      normalize: { x: 320, y: 120 },
      "sales-warehouse": { x: 640, y: 40 },
      "legacy-review": { x: 640, y: 250 },
      "order-review": { x: 640, y: 250 },
    },
    labels: {
      [company.salesSourceId]: "Sales CSV",
      normalize: "Validate orders",
      "sales-warehouse": "Sales warehouse",
      "legacy-review": "Legacy review",
      "order-review": "Order inspection",
    },
  },
};

export const changedPipeline: Definition = {
  ...basePipeline,
  version: 2,
  pipeline: [
    ...basePipeline.pipeline.filter(({ step }) => step !== "legacy-review"),
    { step: "order-review", type: "sink", input_from: ["normalize"] },
  ],
};

export const dashboardSources = {
  before: JSON.stringify(
    {
      id: company.salesDashboardId,
      widget: "Order total",
      measures: ["revenue"],
    },
    null,
    2,
  ),
  after: JSON.stringify(
    {
      id: company.salesDashboardId,
      widget: "Recorded revenue",
      measures: ["revenue"],
    },
    null,
    2,
  ),
};
