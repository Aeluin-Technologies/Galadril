export type ModelCapability =
  "Forecasting" | "Classification" | "Extraction" | "Identity resolution";
export type ModelId =
  | "sales-forecast"
  | "order-classifier"
  | "document-extraction"
  | "supplier-matching";

interface ModelFixture {
  id: ModelId;
  name: string;
  capability: ModelCapability;
  version: string;
  inputs: string;
  outputs: string;
  metric: string;
  provenance: string;
  example: string;
}

export const models: readonly ModelFixture[] = [
  {
    id: "sales-forecast",
    name: "Sales forecast",
    capability: "Forecasting",
    version: "2.4.0",
    inputs: "Monthly revenue by site and product",
    outputs: "Median revenue and quantiles P10 and P90",
    metric: "7.4% WAPE",
    provenance:
      "Sales ingestion · curated revenue observations · forecast snapshot F-024",
    example: "Forecast monthly net sales for the next three months.",
  },
  {
    id: "order-classifier",
    name: "Order classification",
    capability: "Classification",
    version: "1.5.0",
    inputs: "Order channel, shipping status and age",
    outputs: "On track, at risk or delayed",
    metric: "0.91 macro F1",
    provenance: "Order status history · annotated holdout · snapshot C-015",
    example: "Order A-2084 was labeled At risk based on its dispatch status.",
  },
  {
    id: "document-extraction",
    name: "Document extraction",
    capability: "Extraction",
    version: "1.3.2",
    inputs: "Supplier invoice documents",
    outputs: "Amount, currency, due date and supplier identifier",
    metric: "96% field precision",
    provenance:
      "Supplier invoices · reviewed field annotations · snapshot E-132",
    example: "Invoice INV-906 yielded EUR 12,400, due 2027-01-15.",
  },
  {
    id: "supplier-matching",
    name: "Supplier identity matching",
    capability: "Identity resolution",
    version: "0.9.4",
    inputs: "Supplier names, external IDs and addresses",
    outputs: "Candidate matches with review status",
    metric: "0.94 pairwise precision",
    provenance: "Supplier catalog · adjudicated pairs · snapshot I-094",
    example:
      "Two supplier records share a registered address and await review.",
  },
];

export const forecast = [
  { month: "2026-10", median: 224_000, low: 201_000, high: 248_000 },
  { month: "2026-11", median: 236_000, low: 200_000, high: 275_000 },
  { month: "2026-12", median: 248_000, low: 198_000, high: 298_000 },
] as const;

export const backtests = [
  {
    name: "Sales forecast 2.4.0",
    wape: "7.4%",
    mae: "€15,762",
    coverage: "78%",
  },
  {
    name: "Sales forecast 2.3.1",
    wape: "9.1%",
    mae: "€19,383",
    coverage: "73%",
  },
  { name: "Seasonal baseline", wape: "12.8%", mae: "€27,264", coverage: "—" },
];

export const inferenceHistory = [
  {
    id: "F-024",
    modelId: "sales-forecast",
    date: "2026-10-08",
    status: "Available",
  },
  {
    id: "F-023",
    modelId: "sales-forecast",
    date: "2026-09-08",
    status: "Superseded",
  },
  {
    id: "C-015",
    modelId: "order-classifier",
    date: "2026-12-07",
    status: "Available",
  },
  {
    id: "E-132",
    modelId: "document-extraction",
    date: "2026-12-06",
    status: "Available",
  },
  {
    id: "I-094",
    modelId: "supplier-matching",
    date: "2026-12-06",
    status: "Review pending",
  },
];

export type CausalRelationId = "dispatch" | "stock" | "observational";
export interface CausalRelation {
  id: CausalRelationId;
  from: string;
  to: string;
  kind: "Causal hypothesis" | "Observed association";
  lag: string;
  estimate: string;
  interval: string;
  assumption: string;
  evidence: string;
}

export const causalRelations: readonly CausalRelation[] = [
  {
    id: "dispatch",
    from: "Dispatch capacity",
    to: "Late shipments",
    kind: "Causal hypothesis",
    lag: "1 week",
    estimate: "−4.1 pp",
    interval: "−6.4 to −1.8 pp",
    assumption:
      "Treat the staffing rota as fixed and account for demand spikes.",
    evidence: "Synthetic dispatch shift logs and historical shipment events.",
  },
  {
    id: "stock",
    from: "Buffer inventory",
    to: "Late shipments",
    kind: "Causal hypothesis",
    lag: "2 weeks",
    estimate: "−2.3 pp",
    interval: "−5.0 to +0.4 pp",
    assumption:
      "Assume no unobserved supplier disruption changes both buffer and delivery.",
    evidence: "Synthetic stock snapshots and replenishment events.",
  },
  {
    id: "observational",
    from: "Weekly demand",
    to: "Late shipments",
    kind: "Observed association",
    lag: "Same week",
    estimate: "r = 0.62",
    interval: "No causal interval",
    assumption: "Seasonality and promotions may drive both variables.",
    evidence: "Synthetic weekly order counts and late shipment totals.",
  },
];

export type Demand = 0 | 15;
export type Capacity = 0 | 10;

export const scenarioResults = [
  {
    id: "base",
    name: "Reference scenario",
    demand: 0,
    capacity: 0,
    late: 8.5,
    backlog: 640,
    cost: 0,
    tradeOff: "Current staffing and expected demand.",
    mainRisk: "Limited surge capacity.",
  },
  {
    id: "capacity",
    name: "Add evening shift",
    demand: 0,
    capacity: 10,
    late: 5.2,
    backlog: 410,
    cost: 28_000,
    tradeOff: "Extra capacity reduces the backlog and adds labor cost.",
    mainRisk: "Availability of trained staff.",
  },
  {
    id: "surge",
    name: "Demand surge",
    demand: 15,
    capacity: 0,
    late: 13.4,
    backlog: 1050,
    cost: 0,
    tradeOff: "Shipment delays rise at unchanged staffing.",
    mainRisk: "Service-level breaches.",
  },
  {
    id: "surge-capacity",
    name: "Surge with evening shift",
    demand: 15,
    capacity: 10,
    late: 9.1,
    backlog: 770,
    cost: 28_000,
    tradeOff: "An evening shift absorbs part of the demand increase.",
    mainRisk: "Late shipments still exceed the reference.",
  },
] as const;

export const recommendations = [
  {
    id: "dock",
    title: "Open a second dispatch lane",
    constraint: "At most one spare dock",
    bottleneck: "Dispatch · 94% utilization",
    gain: 36,
    cost: 28000,
    risk: "Requires evening supervision",
    observed: "Pilot snapshot · 29 min saved",
  },
  {
    id: "buffer",
    title: "Move buffer stock before peak",
    constraint: "Freezer capacity under 88%",
    bottleneck: "Stock staging · 6.7h queue",
    gain: 24,
    cost: 11500,
    risk: "Consumes reserve storage",
    observed: "Pilot snapshot · 20 min saved",
  },
  {
    id: "schedule",
    title: "Stagger inbound appointments",
    constraint: "Three supplier windows fixed",
    bottleneck: "Receiving · 2.6h queue",
    gain: 15,
    cost: 4200,
    risk: "Supplier adoption",
    observed: "Observation pending",
  },
] as const;

const eur = new Intl.NumberFormat("en-IE", {
  style: "currency",
  currency: "EUR",
  maximumFractionDigits: 0,
});
export const formatEuro = (value: number) => eur.format(value);
