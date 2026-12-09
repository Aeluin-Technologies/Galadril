<script setup lang="ts">
import { company } from "~/data/company";
import {
  aggregateSales,
  formatMeasure,
  metrics,
  monthLabel,
  type Aggregation,
  type Dimension,
  type Metric,
  type SalesObservation,
} from "./model";

const props = withDefaults(
  defineProps<{
    records: readonly SalesObservation[];
    measures: readonly Metric[];
    aggregation?: Aggregation;
    dimension?: Dimension;
    drilldown?: boolean;
  }>(),
  { aggregation: "sum", dimension: "site", drilldown: false },
);
const emit = defineEmits<{
  inspect: [siteId: string];
  filter: [productId: string];
}>();

const dimensionField = {
  site: "siteId",
  product: "productId",
  month: "month",
} as const;
const rowList = computed(() => {
  const entries =
    props.dimension === "site"
      ? company.sites
      : props.dimension === "product"
        ? company.products
        : [...new Set(props.records.map(({ month }) => month))]
            .sort()
            .map((id) => ({ id, name: monthLabel(id) }));
  return entries.flatMap((entry) => {
    const records = props.records.filter(
      (row) => row[dimensionField[props.dimension]] === entry.id,
    );
    return records.length ? [{ ...entry, records }] : [];
  });
});
const columnField = computed(() =>
  props.dimension === "product" ? "siteId" : "productId",
);
const columns = computed(() =>
  (props.dimension === "product" ? company.sites : company.products).filter(
    ({ id }) => props.records.some((row) => row[columnField.value] === id),
  ),
);
const formatted = (
  records: readonly SalesObservation[],
  measure: Metric,
  columnId?: string,
) => {
  const rows = columnId
    ? records.filter((row) => row[columnField.value] === columnId)
    : records;
  return rows.length
    ? formatMeasure(aggregateSales(rows, measure, props.aggregation), measure)
    : "—";
};
</script>

<template>
  <div
    v-if="rowList.length"
    role="region"
    aria-label="Sales pivot scroll area"
    tabindex="0"
    class="overflow-x-auto"
  >
    <UiTable aria-label="Sales pivot">
      <thead>
        <tr>
          <th scope="col">
            {{
              dimension === "site"
                ? "Site"
                : dimension === "product"
                  ? "Product"
                  : "Month"
            }}
          </th>
          <th v-for="column in columns" :key="column.id" scope="col">
            <button
              v-if="drilldown && dimension !== 'product'"
              type="button"
              class="text-primary-foreground underline"
              :aria-label="`Select ${column.name}`"
              @click="emit('filter', column.id)"
            >
              {{ column.name }}
            </button>
            <template v-else>{{ column.name }}</template>
          </th>
          <th scope="col">Total</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rowList" :key="row.id">
          <th scope="row">
            <span>{{ row.name }}</span>
            <button
              v-if="drilldown && dimension === 'site'"
              type="button"
              class="ml-2 text-primary-foreground underline"
              :aria-label="`Inspect ${row.name}`"
              @click="emit('inspect', row.id)"
            >
              Inspect
            </button>
          </th>
          <td v-for="column in columns" :key="column.id">
            <div
              v-for="measure in measures"
              :key="measure"
              class="whitespace-nowrap tabular-nums"
            >
              {{ formatted(row.records, measure, column.id) }}
              <span
                v-if="measures.length > 1"
                class="block text-ui-meta text-muted"
                >{{ metrics[measure] }}</span
              >
            </div>
          </td>
          <td>
            <div
              v-for="measure in measures"
              :key="measure"
              class="whitespace-nowrap font-semibold tabular-nums"
            >
              {{ formatted(row.records, measure) }}
            </div>
          </td>
        </tr>
      </tbody>
      <tfoot>
        <tr>
          <th scope="row" class="p-3 text-left">Grand total</th>
          <td v-for="column in columns" :key="column.id">
            <div
              v-for="measure in measures"
              :key="measure"
              class="whitespace-nowrap font-semibold tabular-nums"
            >
              {{ formatted(records, measure, column.id) }}
            </div>
          </td>
          <td>
            <div
              v-for="measure in measures"
              :key="measure"
              class="whitespace-nowrap font-semibold tabular-nums"
            >
              {{ formatted(records, measure) }}
            </div>
          </td>
        </tr>
      </tfoot>
    </UiTable>
  </div>
  <p v-else class="py-8 text-ui text-muted">
    No observations match the current filters.
  </p>
</template>
