export const workspaces = [
  {
    label: "Build",
    items: [
      {
        title: "Registry",
        to: "/build/registry",
        icon: "registry",
        description: "Review changes to ontologies, pipelines and dashboards.",
      },
      {
        title: "Plugins",
        to: "/build/plugins",
        icon: "plugins",
        description: "Inspect capabilities, contributions and permissions.",
      },
    ],
  },
  {
    label: "Explore",
    items: [
      {
        title: "Object Explorer",
        to: "/explore/objects",
        icon: "objects",
        description: "Follow objects, relationships, timelines and evidence.",
      },
      {
        title: "Data Sources",
        to: "/explore/sources",
        icon: "sources",
        description: "Inspect data ingestion, quality and lineage.",
      },
    ],
  },
  {
    label: "Analyze",
    items: [
      {
        title: "Dashboards",
        to: "/analyze/dashboards",
        icon: "dashboards",
        description: "Consult and configure analytical dashboards.",
      },
      {
        title: "Linked Analysis",
        to: "/analyze/analytics",
        icon: "analytics",
        description:
          "Filter geographical views, charts and pivot tables together.",
      },
      {
        title: "Inference Studio",
        to: "/analyze/inference",
        icon: "inference",
        description: "Examine model results, forecasts and uncertainty.",
      },
      {
        title: "Labs",
        to: "/analyze/labs",
        icon: "labs",
        description: "Review causal, scenario and optimization examples.",
      },
    ],
  },
  {
    label: "Operate",
    items: [
      {
        title: "Operations",
        to: "/operate/runs",
        icon: "operations",
        description:
          "Investigate pipeline executions, bottlenecks and incidents.",
      },
    ],
  },
] as const;

export const destinations = workspaces.flatMap(({ items }) => [...items]);
