<script setup lang="ts">
import {
  ScaleTypes,
  UiCarbonChart,
  type CarbonChartSpec,
} from "@galadril/ui/charts";
const props = defineProps<{
  title: string;
  axis: string;
  unit: string;
  kind: "line" | "bar";
  points: { category: string; group: string; value: number }[];
}>();
const failed = ref(false);
watch(
  () => props.points,
  () => {
    failed.value = false;
  },
);
const spec = computed<CarbonChartSpec>(() => {
  const options = {
    height: "16rem",
    axes: {
      bottom: {
        title: props.axis,
        scaleType: ScaleTypes.LABELS,
        mapsTo: "category",
      },
      left: {
        title: props.unit,
        scaleType: ScaleTypes.LINEAR,
        mapsTo: "value",
        includeZero: props.kind === "bar",
      },
    },
    accessibility: { svgAriaLabel: props.title },
    toolbar: { enabled: false },
    legend: { enabled: props.kind === "line" },
  };
  return props.kind === "line"
    ? { kind: "line", points: props.points, options }
    : { kind: "bar", points: props.points, options };
});
</script>
<template>
  <UiCarbonChart
    v-if="!failed"
    :spec="spec"
    :label="title"
    @render-error="failed = true"
  />
  <p v-else role="status">{{ $t("scenario.chartError") }}</p>
</template>
