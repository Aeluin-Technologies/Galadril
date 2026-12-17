<script setup lang="ts">
import {
  cellFilters,
  type AnalyticsFilter,
  type Definition,
  type PivotAxis,
  type PivotCell,
  type PivotLevel,
  type PivotResult,
  type Widget,
} from "~/utils/analytics/index.ts";
import { cellIndex, levelText, visiblePage } from "~/utils/analyticsVisual.ts";
import { refineAxes } from "~/utils/boards/context";
import Pager from "./Pager.vue";
import Matrix from "./Matrix.vue";
import Slicer from "./Slicer.vue";

const props = defineProps<{
  widget: Widget;
  definition: Definition;
  result: PivotResult;
  filters?: readonly AnalyticsFilter[];
}>();
const emit = defineEmits<{
  select: [filters: AnalyticsFilter[]];
  drill: [cell: PivotCell];
  inspect: [cell: PivotCell];
}>();
const { t } = useI18n();
const page = ref(0);
const generation = ref(0);
const failed = ref(false);
const expanded = ref(false);
const tableId = useId();
const reset = () => {
  generation.value++;
  failed.value = false;
  page.value = 0;
};
watch(() => [props.result, props.widget.kind], reset);
onDeactivated(reset);
onErrorCaptured((_error, _component, info) => {
  if (!plotted.value || failed.value || info.includes("event handler")) return;
  failed.value = true;
  return false;
});

const fields = computed(
  () => new Map(props.definition.fields.map((f) => [f.id, f])),
);
const caption = (part: PivotLevel) =>
  levelText(
    part.value,
    fields.value.get(part.field)?.kind,
    t("analytics.visual.missing"),
    t("analytics.visual.blank"),
  );
const slicerCriteria = computed(() =>
  props.filters?.findLast(
    (item) =>
      item.origin === props.widget.id && item.field === props.widget.rows[0],
  ),
);
const canDrill = computed(
  () =>
    new Set(
      [...props.widget.rows, ...props.widget.columns].filter((id) =>
        refineAxes(props.definition, props.widget, id, 1),
      ),
    ),
);
const lookup = computed(() => cellIndex(props.result.cells));
const select = (cell: PivotCell) => {
  const filters = cellFilters(props.result, cell);
  if (filters.length) emit("select", filters);
};
const relevant = (axes: readonly PivotAxis[], depth: number) =>
  axes.filter((axis) => axis.path.length === depth);
const rows = computed(() =>
  relevant(props.result.rows, props.widget.rows.length),
);
const columns = computed(() =>
  relevant(props.result.columns, props.widget.columns.length),
);
const plotted = computed(() =>
  ["map", "graph", "chart"].includes(props.widget.kind),
);
const collapsible = computed(
  () =>
    plotted.value ||
    (props.widget.kind === "slicer" && props.widget.mode !== "independent"),
);
const capacity = computed(() => (props.widget.kind === "chart" ? 48 : 200));
const windowRows = computed(() =>
  visiblePage(rows.value, page.value, capacity.value),
);
</script>

<template>
  <div class="min-w-0 space-y-3">
    <p
      v-if="!result.cells.length || (!result.total && !result.comparison)"
      role="status"
      class="text-ui text-muted"
    >
      {{ t("analytics.visual.empty") }}
    </p>
    <template v-else>
      <Slicer
        v-if="widget.kind === 'slicer' && widget.mode !== 'independent'"
        :key="generation"
        :criteria="slicerCriteria"
        :rows="rows"
        :caption="caption"
        :result="result"
        @select="emit('select', $event)"
      />
      <template v-if="plotted">
        <div v-if="failed" role="status" class="space-y-2">
          <p class="text-ui text-muted">{{ t("analytics.visual.failed") }}</p>
          <UiButton variant="secondary" size="sm" @click="reset">{{
            t("analytics.visual.retry")
          }}</UiButton>
        </div>
        <Suspense v-else>
          <LazyAnalyticsVisualizationPlot
            v-if="widget.kind === 'chart'"
            :key="generation"
            :widget="widget"
            :rows="windowRows.items"
            :columns="columns"
            :measures="result.measures"
            :lookup="lookup"
            :fields="fields"
            :caption="caption"
            @select="emit('select', $event)"
            @failed="failed = true"
          />
          <LazyAnalyticsVisualizationNetwork
            v-else
            :key="widget.kind + generation"
            :lookup="lookup"
            :widget="widget"
            :rows="windowRows.items"
            :result="result"
            :caption="caption"
            @select="emit('select', $event)"
            @failed="failed = true"
          />
          <template #fallback
            ><p role="status" class="text-ui text-muted">
              {{ t("analytics.visual.loading") }}
            </p></template
          >
        </Suspense>
        <Pager
          :label="widget.title"
          :size="capacity"
          :total="rows.length"
          :index="windowRows.index"
          @page="page = $event"
        />
      </template>
      <UiButton
        v-if="collapsible"
        variant="ghost"
        size="sm"
        :aria-expanded="expanded"
        :aria-controls="tableId"
        @click="expanded = !expanded"
        >{{ t("analytics.visual.details") }}</UiButton
      >
      <div :id="tableId">
        <Matrix
          v-if="expanded || !collapsible"
          :drillable="canDrill"
          :widget="widget"
          :rows="widget.kind === 'pivot' ? result.rows : rows"
          :columns="widget.kind === 'pivot' ? result.columns : columns"
          :measures="result.measures"
          :lookup="lookup"
          :fields="fields"
          :caption="caption"
          :result="result"
          @select="select"
          @inspect="emit('inspect', $event)"
          @drill="emit('drill', $event)"
          @filter="emit('select', [$event])"
        />
      </div>
    </template>
  </div>
</template>
