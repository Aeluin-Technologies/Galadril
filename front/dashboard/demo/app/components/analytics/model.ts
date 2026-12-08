import type { SalesObservation } from "~/data/company";

export type { SalesObservation };

export type Metric = "revenue" | "units";
export type Aggregation = "sum" | "average";
export type Dimension = "site" | "product" | "month";
export type WidgetKind = "metric" | "chart" | "pivot" | "map";

export interface WidgetDefinition {
  id: string;
  title: string;
  kind: WidgetKind;
  source: "sales-ledger" | "shipment-register";
  dimension: Dimension;
  measure: Metric;
  aggregation: Aggregation;
  golRef: "commerce.Sale" | "logistics.Shipment";
  width: "half" | "full";
  linkSelection: boolean;
}

export interface Selection {
  siteIds: readonly string[];
  productIds: readonly string[];
  month: string;
}

export const emptySelection = (): Selection => ({
  siteIds: [],
  productIds: [],
  month: "",
});

export const toggleMember = (values: readonly string[], member: string) =>
  values.includes(member)
    ? values.filter((value) => value !== member)
    : [...values, member];

export const filterSales = (
  sales: readonly SalesObservation[],
  selection: Selection,
) =>
  sales.filter(
    (row) =>
      (!selection.siteIds.length || selection.siteIds.includes(row.siteId)) &&
      (!selection.productIds.length ||
        selection.productIds.includes(row.productId)) &&
      (!selection.month || row.month === selection.month),
  );

export const aggregateSales = (
  records: readonly SalesObservation[],
  metric: Metric,
  aggregation: Aggregation = "sum",
) => {
  const total = records.reduce((sum, record) => sum + record[metric], 0);
  return aggregation === "average" && records.length
    ? total / records.length
    : total;
};

const currencies = new Intl.NumberFormat("en-IE", {
  style: "currency",
  currency: "EUR",
  maximumFractionDigits: 0,
});
const units = new Intl.NumberFormat("en-IE", { maximumFractionDigits: 1 });
const months = new Intl.DateTimeFormat("en-IE", {
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});

export const formatMeasure = (amount: number, metric: Metric) =>
  (metric === "revenue" ? currencies : units).format(amount);

export const monthLabel = (month: string) =>
  months.format(new Date(`${month}-01T00:00:00Z`));

export const metrics: Record<Metric, string> = {
  revenue: "Net revenue",
  units: "Units sold",
};

export const widgetNames: Record<WidgetKind, string> = {
  metric: "KPI",
  chart: "Grouped bar chart",
  pivot: "Pivot table",
  map: "Site map",
};
