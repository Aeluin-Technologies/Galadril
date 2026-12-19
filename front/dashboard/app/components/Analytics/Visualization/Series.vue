<script setup lang="ts">
import {
  ScaleTypes,
  UiCarbonChart,
  type CarbonChartSpec,
} from "@galadril/ui/charts";
import type { plotData } from "~/utils/analyticsVisual.ts";

const props = defineProps<{
  title: string;
  selectable: boolean;
  unit: string;
  labels: readonly string[];
  plot: ReturnType<typeof plotData>;
}>();
const emit = defineEmits<{ select: [index: number]; failed: [] }>();
const { t } = useI18n();
const surface = ref<HTMLElement | null>(null);
const theme = useCanvasTheme(surface);
const names = computed(() =>
  props.plot.lines.map(({ measure }, index) => {
    const role = measure.role ? t("analytics.visual." + measure.role) : "";
    return [String(index + 1), measure.label, role].filter(Boolean).join(" · ");
  }),
);
const layered = computed(
  () =>
    props.plot.highlights.size > 0 ||
    props.plot.lines.some(
      (line) =>
        line.measure.role || line.baseline.some((value) => value !== undefined),
    ),
);
const hasData = computed(() =>
  props.plot.lines.some(
    (line) =>
      line.values.some((value) => value !== undefined) ||
      line.baseline.some((value) => value !== undefined),
  ),
);
const bars = computed<CarbonChartSpec>(() => {
  const color = (key: string) =>
    theme.value?.categories[Number(key) % 14] ?? "";
  const label = (index: unknown) =>
    typeof index === "string" ? (props.labels[Number(index)] ?? "") : "";
  return {
    kind: "bar",
    points: props.labels.flatMap((_, i) =>
      props.plot.lines.flatMap((line, j) => {
        const value = line.values[i];
        return value === undefined
          ? []
          : [{ category: String(i), group: String(j), value }];
      }),
    ),
    options: {
      height: "16rem",
      axes: {
        left: {
          scaleType: ScaleTypes.LINEAR,
          mapsTo: "value",
          title: props.unit,
        },
        bottom: {
          scaleType: ScaleTypes.LABELS,
          mapsTo: "category",
          ticks: { formatter: label },
        },
      },
      toolbar: { enabled: false },
      legend: { enabled: false },
      tooltip: { enabled: false },
      getFillColor: color,
      getStrokeColor: color,
      accessibility: { svgAriaLabel: props.title },
    },
  };
});
const select = (category: string) => {
  if (
    !bars.value.points.some(
      (point) => "category" in point && point.category === category,
    )
  )
    return;
  emit("select", Number(category));
};
</script>

<template>
  <div ref="surface" class="space-y-1">
    <p v-if="!hasData" role="status" class="text-ui text-muted">
      {{ t("analytics.visual.noPlot") }}
    </p>
    <LazyAnalyticsVisualizationLayers
      v-else-if="layered && theme"
      :theme="theme"
      :title="title"
      :unit="unit"
      :labels="labels"
      :names="names"
      :plot="plot"
      @select="emit('select', $event)"
    />
    <template v-else-if="theme">
      <ul class="flex flex-wrap gap-3 text-ui-meta">
        <li
          v-for="(label, index) in names"
          :key="index"
          class="flex items-center gap-1"
        >
          <span
            aria-hidden="true"
            class="size-3"
            :style="{ backgroundColor: theme.categories[index % 14] }"
          />{{ label }}
        </li>
      </ul>
      <UiCarbonChart
        :spec="bars"
        :label="title"
        :selectable="selectable"
        @select-category="select"
        @render-error="emit('failed')"
      />
    </template>
    <p v-if="plot.invalidBand" role="status" class="text-ui-meta text-muted">
      {{ t("analytics.visual.bandWarning") }}
    </p>
    <p v-if="plot.omitted" role="status" class="text-ui-meta text-muted">
      {{ t("analytics.visual.omitted") }}
    </p>
  </div>
</template>
