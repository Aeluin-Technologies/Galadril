<script setup lang="ts">
import type {
  AnalyticsFilter,
  Field,
  Measure,
  PivotAxis,
  PivotCell,
  PivotLevel,
  PivotResult,
  Widget,
} from "~/utils/analytics/index.ts";
import { visiblePage, type cellIndex } from "~/utils/analyticsVisual.ts";
import Pager from "./Pager.vue";

const props = defineProps<{
  widget: Widget;
  drillable: ReadonlySet<string>;
  rows: readonly PivotAxis[];
  columns: readonly PivotAxis[];
  measures: readonly Measure[];
  lookup: ReturnType<typeof cellIndex>;
  fields: ReadonlyMap<string, Field>;
  caption: (part: PivotLevel) => string;
  result: PivotResult;
}>();
const emit = defineEmits<{
  select: [cell: PivotCell];
  inspect: [cell: PivotCell];
  drill: [cell: PivotCell];
  filter: [filter: AnalyticsFilter];
}>();
const { t } = useI18n();
const page = ref(0);
const columnPage = ref(0);
const columnSize = 4;
const rowSize = 10;
const rowWindow = computed(() => visiblePage(props.rows, page.value, rowSize));
const columnCount = computed(
  () => props.columns.length * props.measures.length,
);
const headings = computed(() => {
  const index = Math.max(
    0,
    Math.min(columnPage.value, Math.ceil(columnCount.value / columnSize) - 1),
  );
  const items = [];
  for (
    let i = index * columnSize;
    i < Math.min(columnCount.value, (index + 1) * columnSize);
    i++
  ) {
    const axis = props.columns[Math.floor(i / props.measures.length)];
    const measure = props.measures[i % props.measures.length];
    if (!axis || !measure) continue;
    const labels = axis.path.map((part) => props.caption(part));
    if (axis.subtotal && props.widget.columns.length)
      labels.push(
        t(
          axis.path.length
            ? "analytics.visual.subtotal"
            : "analytics.visual.total",
        ),
      );
    labels.push(measure.label);
    if (measure.role) labels.push(t("analytics.visual." + measure.role));
    if (measure.unit) labels.push(measure.unit);
    items.push({ key: i, axis, measure, label: labels.join(" · ") });
  }
  return { index, items };
});
const entries = computed(() =>
  rowWindow.value.items.map((row) => ({
    row,
    cells: headings.value.items.map((heading) => ({
      ...heading,
      cell: props.lookup(row.key, heading.axis.key, heading.measure.id),
    })),
  })),
);
const readable = (value: string | null) =>
  value ?? t("analytics.visual.unavailable");
</script>

<template>
  <div class="space-y-2">
    <Pager
      :label="t('analytics.visual.columns')"
      :size="columnSize"
      :total="columnCount"
      :index="headings.index"
      @page="columnPage = $event"
    />
    <div
      class="overflow-x-auto"
      role="region"
      :aria-label="widget.title"
      tabindex="0"
    >
      <UiTable>
        <caption class="sr-only">
          {{
            widget.title
          }}
        </caption>
        <thead>
          <tr>
            <th v-if="widget.rows.length" scope="col">
              {{ widget.rows.map((id) => fields.get(id)?.label).join(" / ") }}
            </th>
            <th
              v-for="heading in headings.items"
              :key="heading.key"
              scope="col"
            >
              {{ heading.label }}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="{ row, cells } in entries" :key="row.key">
            <th v-if="widget.rows.length" scope="row">
              <div class="flex flex-col items-start">
                <UiButton
                  v-for="part in row.path"
                  :key="part.field"
                  :disabled="widget.mode === 'independent'"
                  variant="ghost"
                  size="sm"
                  align="start"
                  :aria-label="
                    [
                      t('analytics.visual.select'),
                      fields.get(part.field)?.label,
                      caption(part),
                    ].join(' ')
                  "
                  @click="
                    emit('filter', { field: part.field, values: [part.value] })
                  "
                  >{{ caption(part) }}</UiButton
                >
                <strong v-if="row.subtotal">{{
                  t(
                    row.path.length
                      ? "analytics.visual.subtotal"
                      : "analytics.visual.total",
                  )
                }}</strong>
              </div>
            </th>
            <td v-for="{ key, axis, cell, label } in cells" :key="key">
              <div
                v-if="cell"
                class="min-w-32 space-y-1 py-2 tabular-nums"
                :class="{ 'bg-primary-subtle': cell.highlight > 0 }"
              >
                <UiButton
                  v-if="
                    widget.mode !== 'independent' &&
                    (row.path.length || axis.path.length)
                  "
                  variant="ghost"
                  size="sm"
                  align="start"
                  :aria-label="
                    [
                      t('analytics.visual.select'),
                      ...row.path.map(caption),
                      label,
                      readable(cell.value),
                    ].join(' ')
                  "
                  @click="emit('select', cell)"
                  >{{ readable(cell.value) }}</UiButton
                >
                <strong
                  v-else
                  class="break-words"
                  :class="
                    widget.kind === 'metric' ? 'text-ui-title' : 'text-ui'
                  "
                  >{{ readable(cell.value) }}</strong
                >
                <dl
                  v-if="result.comparison"
                  class="grid grid-cols-2 gap-2 text-ui-meta"
                >
                  <dt>{{ t("analytics.visual.baseline") }}</dt>
                  <dd>{{ readable(cell.baseline) }}</dd>
                  <dt>{{ t("analytics.visual.delta") }}</dt>
                  <dd>{{ readable(cell.delta) }}</dd>
                </dl>
                <p class="text-ui-meta text-muted">
                  {{
                    result.highlighting
                      ? t("analytics.visual.highlights", {
                          n: cell.highlight,
                          total: cell.count,
                        })
                      : t(
                          "analytics.visual.records",
                          { n: cell.count },
                          cell.count,
                        )
                  }}
                </p>
                <div class="flex flex-wrap">
                  <UiButton
                    variant="ghost"
                    size="sm"
                    @click="emit('inspect', cell)"
                    >{{ t("analytics.visual.inspect") }}</UiButton
                  >
                  <UiButton
                    v-if="
                      widget.mode !== 'independent' &&
                      [...row.path, ...axis.path].some((part) =>
                        drillable.has(part.field),
                      )
                    "
                    variant="ghost"
                    size="sm"
                    @click="emit('drill', cell)"
                    >{{ t("analytics.visual.drill") }}</UiButton
                  >
                </div>
              </div>
              <span v-else class="text-ui-meta text-muted">{{
                t("analytics.visual.unavailable")
              }}</span>
            </td>
          </tr>
        </tbody>
      </UiTable>
    </div>
    <Pager
      :label="t('analytics.visual.rows')"
      :size="rowSize"
      :total="rows.length"
      :index="rowWindow.index"
      @page="page = $event"
    />
  </div>
</template>
