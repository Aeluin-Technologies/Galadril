import { company } from "../../data/company.ts";

export type ObjectType = "site" | "product" | "supplier";

export interface KnowledgeObject {
  readonly id: string;
  readonly type: ObjectType;
  readonly name: string;
  readonly description: string;
  readonly detail: string;
}

export interface KnowledgeRelation {
  readonly from: string;
  readonly to: string;
  readonly label: string;
}

export interface KnowledgeCollection {
  readonly id: string;
  readonly name: string;
  readonly members: readonly string[];
}

export type EvidenceKind =
  "Observation" | "Hypothesis" | "Latent identity" | "Inference" | "Decision";

export interface KnowledgeEvidence {
  readonly id: string;
  readonly sourceId: string;
  readonly name: string;
  readonly objectIds: readonly string[];
  readonly summary: string;
  readonly availability: "available" | "restricted" | "unavailable";
  readonly excerpt?: string;
}

export interface KnowledgeEvent {
  readonly date: string;
  readonly objectId: string;
  readonly kind: EvidenceKind;
  readonly title: string;
  readonly detail: string;
  readonly evidenceId?: string;
}

export const objectLabels: Record<ObjectType, string> = {
  site: "Site",
  product: "Product",
  supplier: "Supplier",
};

export const objects: readonly KnowledgeObject[] = [
  ...company.sites.map((site): KnowledgeObject => ({
    id: site.id,
    type: "site",
    name: site.name,
    description: "Distribution site",
    detail: site.region,
  })),
  ...company.products.map((product): KnowledgeObject => ({
    id: product.id,
    type: "product",
    name: product.name,
    description: "Product catalog entry",
    detail: "Industrial equipment",
  })),
  {
    id: "atlas-supply",
    type: "supplier",
    name: "Atlas Supply",
    description: "Component supplier",
    detail: "Approved supplier",
  },
  {
    id: "cirrus-components",
    type: "supplier",
    name: "Cirrus Components",
    description: "Component supplier",
    detail: "Under review",
  },
];

export const relations: readonly KnowledgeRelation[] = [
  ...company.sites.flatMap((site) =>
    company.products
      .filter((product) =>
        company.sales.some(
          (sale) => sale.siteId === site.id && sale.productId === product.id,
        ),
      )
      .map((product) => ({
        from: site.id,
        to: product.id,
        label: "Distributes",
      })),
  ),
  { from: "atlas-supply", to: "relay", label: "Supplies" },
  { from: "atlas-supply", to: "sensor", label: "Supplies" },
  { from: "cirrus-components", to: "gateway", label: "Supplies" },
];

export const evidence: readonly KnowledgeEvidence[] = [
  {
    id: "delivery-register",
    sourceId: "sales-ledger",
    name: "Lyon delivery register",
    objectIds: ["lyon", "relay", "atlas-supply"],
    summary: "Synthetic dispatch register · excerpt from the November close",
    availability: "available",
    excerpt:
      "Lyon accepted the relay shipment under the Atlas Supply account. The dispatch register records an arrival two days after the planned date.",
  },
  {
    id: "stock-check",
    sourceId: "inventory-feed",
    name: "Lille stock reconciliation",
    objectIds: ["lille", "sensor"],
    summary: "Synthetic inventory count · November operations review",
    availability: "available",
    excerpt:
      "Lille counted and reconciled sensor stock for the November review. The counts agreed with the movement log at the close of the review.",
  },
  {
    id: "carrier-notice",
    sourceId: "returns-import",
    name: "Nantes carrier notice",
    objectIds: ["nantes", "gateway"],
    summary: "Synthetic transport notice · preview unavailable",
    availability: "unavailable",
  },
  {
    id: "supplier-addendum",
    sourceId: "supplier-contracts",
    name: "Supplier contract addendum",
    objectIds: ["lyon", "atlas-supply", "cirrus-components"],
    summary: "Synthetic document record · procurement access required",
    availability: "restricted",
  },
];

export const events: readonly KnowledgeEvent[] = [
  {
    date: "2026-11-26",
    objectId: "lyon",
    kind: "Decision",
    title: "Keep manual receiving checks",
    detail: "Operations retained the check until the next receiving review.",
  },
  {
    date: "2026-11-24",
    objectId: "lyon",
    kind: "Inference",
    title: "Relay delivery risk increased",
    detail:
      "A prewritten demo inference based on the late-shipment observation.",
    evidenceId: "delivery-register",
  },
  {
    date: "2026-11-22",
    objectId: "lyon",
    kind: "Latent identity",
    title: "Possible supplier account match",
    detail: "The dispatch name and procurement entry are an unconfirmed match.",
    evidenceId: "supplier-addendum",
  },
  {
    date: "2026-11-20",
    objectId: "lyon",
    kind: "Hypothesis",
    title: "Receiving slots may explain the delay",
    detail:
      "The operations team proposed comparing the dock schedule against arrival times.",
  },
  {
    date: "2026-11-18",
    objectId: "lyon",
    kind: "Observation",
    title: "Relay shipment arrived two days late",
    detail: "The fixture register records the actual arrival.",
    evidenceId: "delivery-register",
  },
  {
    date: "2026-11-13",
    objectId: "lille",
    kind: "Observation",
    title: "November stock count reconciled",
    detail: "The inventory count and movement log are in agreement.",
    evidenceId: "stock-check",
  },
  {
    date: "2026-11-12",
    objectId: "nantes",
    kind: "Observation",
    title: "Carrier notice logged",
    detail: "A notice is present in the transport register.",
    evidenceId: "carrier-notice",
  },
  {
    date: "2026-11-10",
    objectId: "atlas-supply",
    kind: "Decision",
    title: "Supplier approved",
    detail:
      "Procurement recorded its approval in the sample evidence register.",
  },
];

export const collections: readonly KnowledgeCollection[] = [
  {
    id: "receiving-review",
    name: "Receiving review",
    members: ["lyon", "relay", "atlas-supply"],
  },
  {
    id: "inventory-review",
    name: "Inventory review",
    members: ["lille", "nantes", "sensor", "gateway"],
  },
];

export const byId = new Map(objects.map((object) => [object.id, object]));

/** Lists incident edges while retaining the direction relative to the selected object. */
export const adjacent = (objectId: string) =>
  relations.flatMap((edge) => {
    const neighbourId =
      edge.from === objectId
        ? edge.to
        : edge.to === objectId
          ? edge.from
          : undefined;
    const object =
      neighbourId === undefined ? undefined : byId.get(neighbourId);
    return object
      ? [{ edge, object, direction: edge.from === objectId ? "out" : "in" }]
      : [];
  });

/** Applies catalog predicates together and returns a fresh, deterministically ordered list. */
export const findObjects = ({
  type,
  query,
  sort,
  members,
}: {
  type: string;
  query: string;
  sort: "name" | "reverse" | "type";
  members?: readonly string[];
}) => {
  const keyword = query.trim().toLowerCase();
  return objects
    .filter(
      (object) =>
        (!members || members.includes(object.id)) &&
        (!type || type === object.type) &&
        [object.name, object.id, object.detail].some((value) =>
          value.toLowerCase().includes(keyword),
        ),
    )
    .sort((left, right) => {
      const byName = left.name.localeCompare(right.name);
      if (sort === "reverse") return -byName;
      if (sort === "type") return left.type.localeCompare(right.type) || byName;
      return byName;
    });
};
