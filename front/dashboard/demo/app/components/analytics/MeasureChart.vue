<script setup lang="ts">
import { defineAsyncComponent } from "vue";
import { ScaleTypes, type CarbonChartSpec } from "@galadril/ui/charts";
import { company } from "~/data/company";
import {
  aggregateSales,
  formatMeasure,
  metrics,
  monthLabel,
  type Dimension,
  type SalesObservation,
  type WidgetDefinition,
} from "./model";

const CarbonChart = defineAsyncComponent(
  async () => (await import("@galadril/ui/charts")).UiCarbonChart,
);
const props = defineProps<{
  records: readonly SalesObservation[];
  definition: WidgetDefinition;
  interactive: boolean;
  selected: readonly string[];
}>();
const emit = defineEmits<{ select: [dimension: Dimension, key: string] }>();
const monthKeys = [...new Set(company.sales.map(({ month }) => month))].sort();
const dimensions = {
  site: company.sites,
  product: company.products,
  month: monthKeys.map((key) => ({ id: key, name: monthLabel(key) })),
};
const dimensionField = {
  site: "siteId",
  product: "productId",
  month: "month",
} as const;
const rows = computed(() => {
  const { dimension, measure, aggregation } = props.definition;
  return dimensions[dimension].map(({ id, name }) => {
    const records = props.records.filter(
      (row) => row[dimensionField[dimension]] === id,
    );
    return {
      id,
      name,
      value: aggregateSales(records, measure, aggregation),
      observed: records.length > 0,
    };
  });
});

const spec = computed<CarbonChartSpec>(() => ({
  kind: "bar",
  points: rows.value
    .filter(({ observed }) => observed)
    .map(({ name, value }) => ({
      category: name,
      value,
      group: metrics[props.definition.measure],
    })),
  options: {
    height: "15rem",
    axes: {
      left: {
        mapsTo: "value",
        title: props.definition.measure === "revenue" ? "EUR" : "Units",
        scaleType: ScaleTypes.LINEAR,
      },
      bottom: { mapsTo: "category", scaleType: ScaleTypes.LABELS },
    },
    toolbar: { enabled: false },
    legend: { enabled: false },
    accessibility: { svgAriaLabel: props.definition.title },
  },
}));
const selectCategory = (category: string) => {
  const row = rows.value.find(({ name }) => name === category);
  if (row) emit("select", props.definition.dimension, row.id);
};
</script>

<template>
  <div>
    <CarbonChart
      v-if="spec.points.length"
      :spec="spec"
      :label="definition.title"
      :selectable="interactive"
      @select-category="selectCategory"
    />
    <p v-else class="py-8 text-ui text-muted">
      No observations match the current filters.
    </p>
    <ul class="flex flex-wrap gap-2" :aria-label="`${definition.title} values`">
      <li v-for="row in rows" :key="row.id">
        <UiButton
          v-if="interactive"
          variant="ghost"
          size="sm"
          :aria-label="`Filter by ${row.name}`"
          :aria-pressed="selected.includes(row.id)"
          @click="emit('select', definition.dimension, row.id)"
        >
          {{ row.name }} ·
          {{
            row.observed
              ? formatMeasure(row.value, definition.measure)
              : "No data"
          }}
        </UiButton>
        <span v-else class="block border-b border-border px-2 py-1 text-ui">
          {{ row.name }} ·
          {{
            row.observed
              ? formatMeasure(row.value, definition.measure)
              : "No data"
          }}
        </span>
      </li>
    </ul>
  </div>
</template>
