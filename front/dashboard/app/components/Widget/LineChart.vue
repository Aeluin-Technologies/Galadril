<script setup lang="ts">
import {
  ScaleTypes,
  TruncationTypes,
  UiLineChart,
  type LineChartOptions,
  type LineChartPoint,
} from "@galadril/ui/charts";
import type { Component } from "vue";

const props = withDefaults(
  defineProps<{
    title?: string;
    icon?: Component;
    data?: readonly number[];
    categories?: readonly string[];
    color?: string;
    showTooltip?: boolean;
    thresholds?: readonly { value: number; color: string }[];
    preview?: boolean;
  }>(),
  {
    title: undefined,
    icon: undefined,
    data: () => [],
    categories: () => [],
    color: undefined,
    showTooltip: true,
    thresholds: () => [],
    preview: false,
  },
);

const { t, n } = useI18n();
const titleId = useId();
const label = computed(
  () => props.title?.trim() || t("builder.widgets.line_chart"),
);
const failed = ref(false);
const points = computed<LineChartPoint[]>(() =>
  props.data.map((value, index) => ({
    group: label.value,
    category: String(index),
    value,
  })),
);

/** Carbon's discrete domain keys are unique even when display labels repeat. */
function categoryLabel(tick: unknown): string {
  if (typeof tick !== "string") return "";
  return props.categories[Number(tick)] ?? "";
}

const chartOptions = computed<LineChartOptions>(() => ({
  axes: {
    bottom: {
      title: t("builder.chart_category"),
      mapsTo: "category",
      scaleType: ScaleTypes.LABELS,
      ticks: { formatter: categoryLabel },
      truncation: { type: TruncationTypes.NONE },
    },
    left: {
      title: t("builder.chart_value"),
      mapsTo: "value",
      scaleType: ScaleTypes.LINEAR,
      thresholds: props.thresholds.map(({ value, color }) => ({
        value,
        fillColor: color,
      })),
    },
  },
  tabularRepModal: {
    tableCellFormatter: (rows) =>
      rows.map(([group, category, ...values]) => [
        group ?? "",
        categoryLabel(category),
        ...values,
      ]),
  },
  ...(props.color && { color: { scale: { [label.value]: props.color } } }),
  accessibility: { svgAriaLabel: label.value },
  height: "100%",
  legend: { enabled: false },
  toolbar: { enabled: !props.preview },
  tooltip: {
    enabled: props.showTooltip && !props.preview,
    valueFormatter(value: unknown, field: string) {
      if (field === t("builder.chart_category")) return categoryLabel(value);
      if (typeof value === "number") return n(value);
      return typeof value === "string" ? value : "";
    },
  },
}));

watch([points, chartOptions], () => (failed.value = false));
</script>

<template>
  <section :aria-labelledby="titleId" class="cds--tile widget-line-chart">
    <h3 :id="titleId" class="widget-line-chart__title">
      <component :is="icon" v-if="icon" aria-hidden="true" />
      {{ label }}
    </h3>
    <p v-if="failed" role="alert" class="widget-line-chart__state">
      {{ $t("builder.chart_error") }}
    </p>
    <UiLineChart
      v-else-if="points.length"
      :label="label"
      :points="points"
      :options="chartOptions"
      class="widget-line-chart__plot"
      @render-error="failed = true"
    />
    <p v-else class="widget-line-chart__state" role="status">
      {{ $t("builder.chart_empty") }}
    </p>
  </section>
</template>

<style scoped>
.widget-line-chart {
  display: flex;
  flex-direction: column;
  block-size: 100%;
  min-inline-size: 0;
  gap: var(--ui-space-05);
  padding: var(--ui-space-05);
}

.widget-line-chart__title {
  display: flex;
  align-items: center;
  gap: var(--ui-space-03);
  overflow-wrap: anywhere;
  font-size: 0.875rem;
  font-weight: 600;
}

.widget-line-chart__title > svg {
  flex: none;
  inline-size: 1rem;
  block-size: 1rem;
}

.widget-line-chart__plot {
  flex: 1;
  min-block-size: 0;
}

.widget-line-chart__state {
  margin-block: auto;
  color: var(--cds-text-secondary);
  font-size: 0.875rem;
  text-align: center;
}
</style>
