<script setup lang="ts">
import {
  ChartTypes,
  ScaleTypes,
  UiCarbonChart,
  type CarbonChartSpec,
} from "@galadril/ui/charts";
import { company } from "~/data/company";
import { forecast, formatEuro } from "./fixtures";

const chartFailed = ref(false);
const observations = computed(() => {
  const values = new Map<string, number>();
  for (const sale of company.sales) {
    const month = sale.month.slice(0, 7);
    if (month >= forecast[0].month) continue;
    values.set(month, (values.get(month) ?? 0) + sale.revenue);
  }
  return [...values].sort(([first], [second]) => first.localeCompare(second));
});

const date = (month: string) => new Date(`${month}-01T00:00:00Z`);
const calibrationLabel = "P10–P90 interval";
const chart = computed<CarbonChartSpec>(() => ({
  kind: "combo",
  points: [
    ...observations.value.map(([month, value]) => ({
      group: "Observed revenue",
      date: date(month),
      value,
    })),
    ...forecast.flatMap(({ month, median, low, high }) => [
      {
        group: calibrationLabel,
        date: date(month),
        value: median,
        lower: low,
        upper: high,
      },
      { group: "Median forecast", date: date(month), value: median },
    ]),
  ],
  options: {
    height: "19rem",
    axes: {
      bottom: { scaleType: ScaleTypes.TIME, mapsTo: "date" },
      left: { mapsTo: "value", title: "Monthly revenue (EUR)" },
    },
    bounds: { lowerBoundMapsTo: "lower", upperBoundMapsTo: "upper" },
    comboChartTypes: [
      {
        type: ChartTypes.AREA,
        correspondingDatasets: [calibrationLabel],
      },
      {
        type: ChartTypes.LINE,
        correspondingDatasets: ["Observed revenue", "Median forecast"],
      },
    ],
    toolbar: { enabled: false },
    accessibility: {
      svgAriaLabel:
        "Observed sales and three-month median forecast with P10 to P90 interval",
    },
  },
}));
</script>

<template>
  <UiCard
    title="Revenue outlook"
    :description="`${company.name} · Monthly revenue · October to December 2026 · Synthetic forecast`"
  >
    <UiCarbonChart
      v-if="!chartFailed"
      :spec="chart"
      label="Sales forecast chart"
      @render-error="chartFailed = true"
    />
    <p v-else role="status" class="mb-4 text-ui text-muted">
      The chart could not render. The forecast values are available in the
      table.
    </p>
    <div class="overflow-x-auto">
      <UiTable>
        <caption class="sr-only">
          Sales forecast values
        </caption>
        <thead>
          <tr>
            <th scope="col">Month</th>
            <th scope="col">P10</th>
            <th scope="col">Median (P50)</th>
            <th scope="col">P90</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in forecast" :key="row.month">
            <th scope="row">{{ row.month }}</th>
            <td>{{ formatEuro(row.low) }}</td>
            <td>{{ formatEuro(row.median) }}</td>
            <td>{{ formatEuro(row.high) }}</td>
          </tr>
        </tbody>
      </UiTable>
    </div>
    <p class="mt-3 text-ui-meta text-muted">
      The shaded region is a predictive interval from the saved fixture. It
      describes uncertainty in future monthly observations.
    </p>
  </UiCard>
</template>
