/** Declarative projections. The Gateway owns every source grant and generation. */
export type StoredSource = {
  fields: string[];
  symbol?: string;
  revision?: string;
} & (
  | {
      kind: "instances";
      ids: string[];
      installation: {
        capability_id: string;
        version: string;
        revision: string;
        workspace_id: string;
      };
    }
  | {
      kind: "events" | "history";
      ids: string[];
      start_ms: number;
      end_ms: number;
    }
  | { kind: "pipeline"; pipeline: string; step: string; run: string }
  | { kind: "causal"; ids: string[]; run?: string }
);

/** A source defines a single observation grain. */
export interface Source {
  id: string;
  label: string;
  grain: string;
  input: StoredSource;
}
/** Analytical projection alias associated with one source. */
export interface Field {
  id: string;
  label: string;
  source: string;
  kind: "text" | "boolean" | "decimal" | "integer" | "timestamp" | "relation";
  unit?: string;
  many?: boolean;
  semantic?: string;
}
/** Scalar aggregates consume original observations at the given grain. */
export interface Measure {
  id: string;
  label: string;
  source: string;
  field: string;
  op:
    "count" | "distinct" | "sum" | "mean" | "ratio" | "min" | "max" | "median";
  denominator?: string;
  unit?: string;
  role?:
    | "observed"
    | "forecast"
    | "lower"
    | "upper"
    | "discovery"
    | "causal"
    | "simulated"
    | "evaluated";
  nonAdditive?: string[];
}
/** Coarse-to-fine levels within a source. */
export interface Hierarchy {
  id: string;
  label: string;
  levels: string[];
}
/** Join keys carry declared cardinality independently from the row identifier. */
export interface Relation {
  id: string;
  from: string;
  to: string;
  cardinality: "oneToOne" | "manyToOne" | "manyToMany";
}
/** Dimensions in widget order define drill depth. */
export interface Widget {
  id: string;
  title: string;
  kind: "pivot" | "chart" | "map" | "graph" | "table" | "slicer" | "metric";
  rows: string[];
  columns: string[];
  measures: string[];
  group?: string;
  mode?: "filter" | "highlight" | "scope" | "independent";
  width?: number;
}
/** Selections persist references under a pinned data revision. */
export interface SavedSelection {
  field: string;
  source: string;
  indices: number[];
  mode: "filter" | "highlight" | "scope" | "compare";
  origin: string;
}
/** Collections are either static ordinal sets or conjunctive criteria. */
export interface Collection {
  id: string;
  label: string;
  source: string;
  indices: number[];
  dynamic?: SavedSelection[];
}
/** Pins cover all sources in the definition. */
export interface State {
  pins: Record<string, string>;
  selections: SavedSelection[];
  collections: Collection[];
}
/** Versioned, untrusted until parsed and authorized. */
export interface Definition {
  version: 1;
  title: string;
  group?: string;
  sources: Source[];
  fields: Field[];
  measures: Measure[];
  hierarchies?: Hierarchy[];
  relations?: Relation[];
  widgets: Widget[];
  state?: State;
}
/** Templates cannot supply persistent state or storage coordinates. */
export type DashboardTemplate = Omit<Definition, "sources" | "state"> & {
  sources: (Omit<Source, "input"> & {
    input: Pick<StoredSource, "kind" | "fields">;
  })[];
};
/** Current or historical authorized definition. */
export interface Dashboard {
  id: string;
  revision: string;
  previous: string | null;
  shared: boolean;
  owned: boolean;
  definition: Definition;
  /** Gateway removed selections whose pins no longer refer to this projection. */
  stale?: true;
}
/** Bounded index page. */
export interface DashboardPage {
  items: (Pick<Dashboard, "id" | "revision" | "owned" | "shared"> & {
    title: string;
  })[];
  after: string | null;
}
/** Strings preserve exact integers, decimal and UTC millisecond coordinates. */
export type Scalar = string | boolean | null;
export type CellValue = Scalar | readonly string[];
/** Row identity is unique within one projection, even for repeated source ids. */
export interface AnalyticsRow {
  readonly id: string;
  readonly source: string;
  readonly index: number;
  readonly values: Readonly<Record<string, CellValue>>;
}
/** Live authorized source projection with independently pinned generation. */
export interface Projection {
  readonly snapshot: string;
  readonly rows: readonly AnalyticsRow[];
  readonly ids: readonly string[];
  readonly symbol: string;
  readonly revision: string;
  readonly generation?: string;
  readonly types: Readonly<Record<string, string>>;
}
/** Complete, reauthorized snapshot. */
export interface Snapshot {
  readonly snapshot: string;
  readonly sources: Readonly<Record<string, Projection>>;
}
/** Predicates are ANDed. Ranges include both limits. */
export interface AnalyticsFilter {
  field: string;
  values?: readonly Scalar[];
  min?: string;
  max?: string;
  indices?: readonly number[];
  origin?: string;
  mode?: SavedSelection["mode"];
}
/** Path components preserve nulls separately from text. */
export interface PivotLevel {
  readonly field: string;
  readonly value: Scalar;
}
export interface PivotAxis {
  readonly key: string;
  readonly path: readonly PivotLevel[];
  readonly subtotal: boolean;
}
/** Rounded decimal presentation and lossless fraction, with baseline and highlights. */
export interface PivotCell {
  readonly row: string;
  readonly column: string;
  readonly measure: string;
  readonly value: string | null;
  readonly exact: string | null;
  readonly baseline: string | null;
  readonly delta: string | null;
  readonly count: number;
  readonly highlight: number;
}
/** Sparse cells. Grand totals are the axes with an empty path. */
export interface PivotResult {
  readonly rows: readonly PivotAxis[];
  readonly columns: readonly PivotAxis[];
  readonly cells: readonly PivotCell[];
  readonly measures: readonly Measure[];
  readonly total: number;
  readonly comparison: boolean;
  readonly highlighting: boolean;
}
export type AnalyticsField = Field;
export type AnalyticsMeasure = Measure;
