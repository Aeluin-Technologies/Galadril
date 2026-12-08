import type {
  AreaChartOptions,
  BarChartOptions,
  ComboChartOptions,
  DonutChartOptions,
  LineChartOptions,
  PieChartOptions,
} from "@carbon/charts/interfaces";

/** Image export is available once the renderer reports readiness. */
export interface CarbonChartHandle {
  downloadPng(): boolean;
}

/** A line observation uses a date or an ordered category on the horizontal axis. */
export type LineChartPoint = {
  group: string;
  value: number;
} & ({ date: Date } | { category: string });

/** A chart specification preserves the data shape and options for each renderer. */
export type CarbonChartSpec =
  | {
      kind: "line";
      points: readonly LineChartPoint[];
      options: LineChartOptions;
    }
  | {
      kind: "bar";
      points: readonly { group: string; category: string; value: number }[];
      options: BarChartOptions;
    }
  | {
      kind: "combo";
      points: readonly (LineChartPoint & { lower?: number; upper?: number })[];
      options: ComboChartOptions & Pick<AreaChartOptions, "bounds">;
    }
  | {
      kind: "pie";
      points: readonly { group: string; value: number }[];
      options: PieChartOptions;
    }
  | {
      kind: "donut";
      points: readonly { group: string; value: number }[];
      options: DonutChartOptions;
    };
