<script setup lang="ts">
import { computed, ref } from "vue";
import {
  ScaleTypes,
  TruncationTypes,
  UiLineChart,
  type LineChartOptions,
} from "../../../src/charts";

const visible = ref(true);
const error = ref(false);
const timePoints = [
  { group: "Example", date: new Date("2026-01-01"), value: 3 },
  { group: "Example", date: new Date("2026-01-02"), value: 5 },
];
const categoryPoints = [
  { group: "Example", category: "first", value: 0 },
  { group: "Example", category: "second", value: 8 },
];
const categories: Record<string, string> = { first: "Before", second: "After" };
const route = useRoute();
const ordered = computed(() => route.query.axis === "category");
const options = computed<LineChartOptions>(() => ({
  axes: {
    bottom: ordered.value
      ? {
          mapsTo: "category",
          scaleType: ScaleTypes.LABELS,
          truncation: { type: TruncationTypes.NONE },
          ticks: {
            formatter: (key: unknown) =>
              typeof key === "string" ? (categories[key] ?? "") : "",
          },
        }
      : { mapsTo: "date", scaleType: ScaleTypes.TIME },
    left: {
      mapsTo: "value",
      thresholds: ordered.value ? [{ value: 6 }] : undefined,
    },
  },
  height: "240px",
}));
</script>

<template>
  <main class="space-y-4 p-4">
    <h1 class="text-ui-title">Chart adapter</h1>
    <UiButton @click="visible = !visible">
      {{ visible ? "Hide chart" : "Show chart" }}
    </UiButton>
    <KeepAlive>
      <UiLineChart
        v-if="visible"
        :points="ordered ? categoryPoints : timePoints"
        :options="options"
        label="Example line chart"
        @render-error="error = true"
      />
    </KeepAlive>
    <p>{{ ordered ? "Before: 0. After: 8." : "Example values: 3 and 5." }}</p>
    <p v-if="error" role="alert">Could not render the chart.</p>
  </main>
</template>
