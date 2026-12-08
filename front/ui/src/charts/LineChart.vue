<script setup lang="ts">
import type { LineChartOptions } from "@carbon/charts/interfaces";
import Chart from "./Chart.vue";
import type { LineChartPoint } from "./types";

defineProps<{
  points: readonly LineChartPoint[];
  options: LineChartOptions;
  label: string;
}>();
const emit = defineEmits<{ renderError: [error: unknown] }>();
</script>

<template>
  <Chart
    :spec="{ kind: 'line', points, options }"
    :label="label"
    @render-error="emit('renderError', $event)"
  />
</template>
