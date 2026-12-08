import { company } from "~/data/company";
import type { SalesObservation } from "~/data/company";
import type { WidgetDefinition, WidgetKind } from "./model";

export interface DashboardDefinition {
  id: string;
  title: string;
  domain: "Finance" | "Operations" | "Geography";
  description: string;
  widgets: WidgetDefinition[];
}

// Partial fulfillment is a fixed fixture for each facility in this scenario.
const fillRate = { lyon: 0.96, lille: 0.98, nantes: 0.93 };
const shipments = company.sales.map((sale) => ({
  ...sale,
  units: Math.floor(sale.units * fillRate[sale.siteId]),
  revenue: 0,
}));

/** Source adapters expose a consistent grain without changing the saved definition. */
export const observationsBySource: Record<
  WidgetDefinition["source"],
  readonly SalesObservation[]
> = {
  "sales-ledger": company.sales,
  "shipment-register": shipments,
};

export const dashboardWidget = (
  id: string,
  title: string,
  kind: WidgetKind,
  settings: Partial<WidgetDefinition> = {},
): WidgetDefinition => ({
  id,
  title,
  kind,
  source: "sales-ledger",
  dimension: "site",
  measure: "revenue",
  aggregation: "sum",
  golRef: "commerce.Sale",
  width: "half",
  linkSelection: true,
  ...settings,
});

export const dashboards: readonly DashboardDefinition[] = [
  {
    id: "sales-overview",
    title: "Sales overview",
    domain: "Finance",
    description:
      "Follow net revenue and volumes over time, then compare product mix by site.",
    widgets: [
      dashboardWidget("net-revenue", "Net revenue", "metric"),
      dashboardWidget("units-sold", "Units sold", "metric", {
        measure: "units",
      }),
      dashboardWidget("monthly-trend", "Monthly revenue", "chart", {
        dimension: "month",
        width: "full",
      }),
      dashboardWidget("sales-pivot", "Sales by site and product", "pivot", {
        width: "full",
      }),
    ],
  },
  {
    id: "fulfillment-overview",
    title: "Fulfillment overview",
    domain: "Operations",
    description:
      "Review synthetic shipped volumes and compare product distribution across facilities.",
    widgets: [
      dashboardWidget("shipped-volume", "Shipped units", "metric", {
        measure: "units",
        source: "shipment-register",
        golRef: "logistics.Shipment",
      }),
      dashboardWidget("facility-volume", "Units by site", "chart", {
        measure: "units",
        source: "shipment-register",
        golRef: "logistics.Shipment",
      }),
      dashboardWidget("fulfillment-pivot", "Shipment mix", "pivot", {
        measure: "units",
        source: "shipment-register",
        golRef: "logistics.Shipment",
        width: "full",
      }),
    ],
  },
  {
    id: "site-performance",
    title: "Site performance",
    domain: "Geography",
    description:
      "Compare activity across H3-indexed facilities and drill into regional sales.",
    widgets: [
      dashboardWidget("network-map", "Facility coverage", "map"),
      dashboardWidget("site-revenue", "Revenue by site", "chart"),
      dashboardWidget("network-product", "Product mix", "pivot", {
        dimension: "product",
        width: "full",
      }),
    ],
  },
];

/** Snapshot a dashboard revision without sharing editable widget references. */
export const snapshotWidgets = (widgets: readonly WidgetDefinition[]) =>
  widgets.map((widget) => ({ ...widget }));

export const definitionJson = (
  id: string,
  widgets: readonly WidgetDefinition[],
) => JSON.stringify({ dashboard: id, widgets }, null, 2);
