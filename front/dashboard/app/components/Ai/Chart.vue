<script setup lang="ts">
import {
  ScaleTypes,
  UiCarbonChart,
  type CarbonChartHandle,
  type CarbonChartSpec,
} from "@galadril/ui/charts";
import type { ChartSpec } from "~/utils/pengolo-markdown";
import { tableWorkbook, downloadBlob } from "~/utils/pengolo-export";
const props = defineProps<{ chart: ChartSpec }>();
const viewTable = ref(false);
const error = ref("");
const figure = ref<HTMLElement | null>(null);
const theme = useCanvasTheme(figure);
const chartView = ref<{
  getDataURL(options: {
    type: "png";
    pixelRatio: number;
    backgroundColor: string;
  }): string;
} | null>(null);
const carbonView = ref<CarbonChartHandle | null>(null);
const carbonReady = ref(false);
const circular = computed(
  () => props.chart.type === "pie" || props.chart.type === "donut",
);
const useLegacyRenderer = computed(() => {
  const { labels, series } = props.chart;
  if (new Set(labels).size !== labels.length) return true;
  if (!circular.value)
    return new Set(series.map(({ name }) => name)).size !== series.length;

  // Carbon circular charts represent one non-negative distribution.
  const values = series[0]?.values ?? [];
  return (
    series.length !== 1 ||
    values.some((value) => value < 0) ||
    !values.some((value) => value > 0)
  );
});
const rows = computed(() => [
  ["Label", ...props.chart.series.map((series) => series.name)],
  ...props.chart.labels.map((label, index) => [
    label,
    ...props.chart.series.map((series) => String(series.values[index])),
  ]),
]);
const carbonSpec = computed<CarbonChartSpec | undefined>(() => {
  const appearance = theme.value;
  if (!appearance || useLegacyRenderer.value) return;

  const { type, labels, series } = props.chart;
  const groups =
    type === "pie" || type === "donut"
      ? labels
      : series.map(({ name }) => name);
  const colors = new Map(
    groups.map((group, index) => [
      group,
      appearance.categories[index % appearance.categories.length] ??
        appearance.text,
    ]),
  );
  if (type === "bar" || type === "line") {
    for (const { name, color } of series) {
      if (color) colors.set(name, color);
    }
  }
  const colorFor = (group: string) => colors.get(group) ?? appearance.text;
  const commonOptions = {
    theme: "g10",
    height: "340px",
    accessibility: { svgAriaLabel: props.chart.title || "Chart" },
    toolbar: { enabled: false },
    fileDownload: { fileName: "pengolo-chart" },
    getFillColor: colorFor,
    getStrokeColor: colorFor,
  };
  const labeledValues = (values: readonly number[]) =>
    labels.flatMap((label, index) => {
      const value = values[index];
      return value === undefined ? [] : [{ label, value }];
    });

  if (type === "pie" || type === "donut") {
    const points = labeledValues(series[0]?.values ?? []).map(
      ({ label, value }) => ({
        group: label,
        value,
      }),
    );
    return type === "pie"
      ? { kind: "pie", points, options: commonOptions }
      : { kind: "donut", points, options: commonOptions };
  }

  const points = series.flatMap(({ name, values }) =>
    labeledValues(values).map(({ label, value }) => ({
      group: name,
      category: label,
      value,
    })),
  );
  const options = {
    ...commonOptions,
    axes: {
      bottom: { mapsTo: "category", scaleType: ScaleTypes.LABELS },
      left: {
        mapsTo: "value",
        scaleType: ScaleTypes.LINEAR,
        includeZero: type === "bar",
      },
    },
  };
  return type === "line"
    ? { kind: "line", points, options }
    : { kind: "bar", points, options };
});

const legacyOptions = computed(() => {
  const appearance = theme.value;
  if (!appearance || !useLegacyRenderer.value) return;

  const textStyle = { color: appearance.text, fontFamily: appearance.font };
  const axisLabel = { color: appearance.mutedText };
  const axisLine = { lineStyle: { color: appearance.strongBorder } };
  return {
    animation: false,
    color: appearance.categories.slice(),
    textStyle,
    tooltip: {
      trigger: circular.value ? "item" : "axis",
      renderMode: "richText",
      backgroundColor: appearance.surface,
      borderColor: appearance.border,
      textStyle,
    },
    legend: { bottom: 0, type: "scroll", textStyle },
    grid: { top: 20, left: 50, right: 20, bottom: 70, containLabel: true },
    ...(circular.value
      ? {}
      : {
          xAxis: {
            type: "category",
            data: props.chart.labels,
            axisLabel,
            axisLine,
          },
          yAxis: {
            type: "value",
            axisLabel,
            axisLine,
            splitLine: { lineStyle: { color: appearance.border } },
          },
        }),
    series: props.chart.series.map((series) =>
      circular.value
        ? {
            name: series.name,
            type: "pie",
            radius: props.chart.type === "donut" ? ["38%", "65%"] : "65%",
            label: textStyle,
            data: props.chart.labels.map((name, index) => ({
              name,
              value: series.values[index],
            })),
          }
        : {
            name: series.name,
            type: props.chart.type,
            data: series.values,
            itemStyle: series.color ? { color: series.color } : undefined,
          },
    ),
  };
});
async function spreadsheet() {
  try {
    downloadBlob(
      new Blob([await tableWorkbook(rows.value)], {
        type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      }),
      "pengolo-chart.xlsx",
    );
  } catch {
    error.value = "The spreadsheet could not be exported.";
  }
}
function image() {
  try {
    if (carbonSpec.value) {
      if (carbonView.value?.downloadPng()) return;
      throw new Error("Chart unavailable");
    }
    const appearance = theme.value;
    if (!appearance) throw new Error("Chart theme unavailable");
    const url = chartView.value?.getDataURL({
      type: "png",
      pixelRatio: 2,
      backgroundColor: appearance.surface,
    });
    if (!url) throw new Error("Chart unavailable");
    const link = document.createElement("a");
    link.href = url;
    link.download = "pengolo-chart.png";
    link.click();
  } catch {
    error.value = "The chart could not be exported.";
  }
}
</script>

<template>
  <figure
    ref="figure"
    class="p-chart cds--layer-one"
    :aria-label="chart.title || 'Chart'"
  >
    <figcaption v-if="chart.title">{{ chart.title }}</figcaption>
    <div class="p-chart-actions">
      <UiButton variant="ghost" @click="viewTable = !viewTable">{{
        viewTable ? "View chart" : "View as table"
      }}</UiButton>
      <UiButton variant="ghost" @click="spreadsheet">Download Excel</UiButton>
      <UiButton
        variant="ghost"
        :disabled="viewTable || (!carbonReady && !legacyOptions)"
        @click="image"
        >Download image</UiButton
      >
    </div>
    <div v-if="viewTable" class="p-chart-table">
      <UiTable>
        <thead>
          <tr>
            <th v-for="(cell, index) in rows[0]" :key="index">{{ cell }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, index) in rows.slice(1)" :key="index">
            <td v-for="(cell, column) in row" :key="column">{{ cell }}</td>
          </tr>
        </tbody>
      </UiTable>
    </div>
    <UiCarbonChart
      v-else-if="carbonSpec"
      ref="carbonView"
      :spec="carbonSpec"
      :label="chart.title || 'Chart'"
      @ready="carbonReady = $event"
      @render-error="error = 'The chart could not be displayed.'"
    />
    <VChart
      v-else-if="legacyOptions"
      ref="chartView"
      class="p-chart-view"
      :option="legacyOptions"
      :init-options="{ renderer: 'canvas' }"
      autoresize
    />
    <p v-if="error" role="alert" class="p-error">{{ error }}</p>
  </figure>
</template>
