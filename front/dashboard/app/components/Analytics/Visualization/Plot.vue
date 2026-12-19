<script setup lang="ts">
import type {
  AnalyticsFilter,
  Field,
  Measure,
  PivotAxis,
  PivotLevel,
  Widget,
} from "~/utils/analytics/index.ts";
import {
  type cellIndex,
  plotData,
  visiblePage,
} from "~/utils/analyticsVisual.ts";
import Brush from "./Brush.vue";
import Pager from "./Pager.vue";
import Series from "./Series.vue";

const props = defineProps<{
  widget: Widget;
  rows: readonly PivotAxis[];
  columns: readonly PivotAxis[];
  measures: readonly Measure[];
  fields: ReadonlyMap<string, Field>;
  caption: (part: PivotLevel) => string;
  lookup: ReturnType<typeof cellIndex>;
}>();
const emit = defineEmits<{
  select: [filters: AnalyticsFilter[]];
  failed: [];
}>();
const { t } = useI18n();
const page = ref(0);
const unitPage = ref(0);
const column = computed(() => visiblePage(props.columns, page.value, 1));
const selected = computed(() => column.value.items[0]);
const labels = computed(() =>
  props.rows.map((row) => row.path.map(props.caption).join(" / ")),
);
const field = computed(() => props.fields.get(props.widget.rows[0] ?? ""));
const members = computed(() => {
  const unique = new Map<string, PivotLevel>();
  for (const row of props.rows) {
    const level = row.path[0];
    if (level) unique.set(JSON.stringify(level.value), level);
  }
  return [...unique.values()];
});
const groups = computed(() => {
  const units = new Map<string, Measure[]>();
  for (const measure of props.measures) {
    const unit = measure.unit ?? "";
    const series = units.get(unit) ?? [];
    series.push(measure);
    units.set(unit, series);
  }
  return Array.from(units);
});
const unitWindow = computed(() => visiblePage(groups.value, unitPage.value, 3));
const facets = computed(() =>
  unitWindow.value.items.map(([unit, measures]) => ({
    unit,
    plot: plotData(
      measures,
      props.rows.map((row) => row.key),
      selected.value?.key ?? "[]",
      props.lookup,
    ),
  })),
);
const highlighted = computed(() => {
  const result = new Set<string>();
  for (const facet of facets.value)
    for (const index of facet.plot.highlights) {
      const part = props.rows[index]?.path[0];
      if (part) result.add(JSON.stringify(part.value));
    }
  return result;
});
const select = (index: number) => {
  const row = props.rows[index];
  if (!row || !selected.value) return;
  emit(
    "select",
    [...row.path, ...selected.value.path].map((part) => ({
      field: part.field,
      values: [part.value],
    })),
  );
};
</script>

<template>
  <div class="space-y-3">
    <Pager
      :index="column.index"
      :size="1"
      :total="columns.length"
      :label="t('analytics.visual.columns')"
      @page="page = $event"
    />
    <p v-if="selected?.path.length" class="text-ui">
      {{ selected.path.map(caption).join(" / ") }}
    </p>
    <Pager
      :index="unitWindow.index"
      :size="3"
      :total="groups.length"
      :label="t('analytics.visual.measure')"
      @page="unitPage = $event"
    />
    <Series
      v-for="facet in facets"
      :key="facet.unit"
      :title="widget.title"
      :unit="facet.unit"
      :selectable="widget.mode !== 'independent'"
      :labels="labels"
      :plot="facet.plot"
      @select="select"
      @failed="emit('failed')"
    />
    <p class="text-ui-meta text-muted">{{ t("analytics.visual.ordinal") }}</p>
    <p
      v-if="measures.some((m) => m.role && m.role !== 'observed')"
      class="text-ui-meta text-muted"
    >
      {{ t("analytics.visual.evidence") }}
    </p>
    <Brush
      v-if="members.length && field && widget.mode !== 'independent'"
      :key="rows[0]?.key"
      :members="members"
      :caption="caption"
      :field="field"
      :highlights="highlighted"
      @select="emit('select', $event)"
    />
  </div>
</template>
