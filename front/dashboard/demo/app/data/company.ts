const sites = [
  {
    id: "lyon",
    name: "Lyon distribution centre",
    region: "Auvergne-Rhône-Alpes",
  },
  { id: "lille", name: "Lille distribution centre", region: "Hauts-de-France" },
  {
    id: "nantes",
    name: "Nantes distribution centre",
    region: "Pays de la Loire",
  },
] as const;

const products = [
  { id: "relay", name: "Industrial relay" },
  { id: "sensor", name: "Temperature sensor" },
  { id: "gateway", name: "Edge gateway" },
] as const;

export type SiteId = (typeof sites)[number]["id"];
export type ProductId = (typeof products)[number]["id"];

/** One month's observed sales for a fictional site and product. Revenue is in EUR. */
export interface SalesObservation {
  siteId: SiteId;
  productId: ProductId;
  month: string;
  units: number;
  revenue: number;
}

const months = [
  "2026-04",
  "2026-05",
  "2026-06",
  "2026-07",
  "2026-08",
  "2026-09",
];
const prices = { relay: 48, sensor: 72, gateway: 190 };
const sales: SalesObservation[] = sites.flatMap(({ id: siteId }, site) =>
  products.flatMap(({ id: productId }, product) =>
    months.map((month, period) => {
      const units =
        185 +
        site * 29 -
        product * 40 +
        period * 12 +
        ((site + product + period) % 4) * 9;
      return {
        siteId,
        productId,
        month,
        units,
        revenue: units * prices[productId],
      };
    }),
  ),
);

export const company = {
  name: "Meridian Supply",
  sites,
  products,
  sales,
  salesPipelineId: "sales-ingestion",
  salesDashboardId: "sales-overview",
  salesSourceId: "sales-ledger",
  salesRunId: "run-1048",
} as const;
