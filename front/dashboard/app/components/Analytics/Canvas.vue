<script setup lang="ts">
import {
  AnalyticsEngine,
  matchingRows,
  type Definition,
  type Snapshot,
  type Widget,
  type AnalyticsFilter,
  type AnalyticsRow,
  type PivotCell,
  type PivotResult,
} from "~/utils/analytics/index";
import {
  changeSelection,
  evaluateViews,
  refineAxes,
  relatedSources,
} from "~/utils/boards/context";

const props = defineProps<{
  definition: Definition;
  snapshot: Snapshot;
  external: AnalyticsFilter[];
  intent: string;
  editing: boolean;
}>();
const filters = defineModel<AnalyticsFilter[]>({ required: true });
const emit = defineEmits<{
  revise: [next: Definition];
  configure: [widget: Widget];
}>();
const { t } = useI18n();
const engine = new AnalyticsEngine();
const details = shallowRef<readonly AnalyticsRow[]>([]);
const underlying = shallowRef<readonly AnalyticsRow[]>([]);
const across = ref("");
const related = computed(() =>
  relatedSources(props.definition, underlying.value[0]?.source ?? ""),
);
const navigate = (id: string | undefined) => {
  const source = underlying.value[0]?.source;
  const key = props.definition.fields.find(
    (field) => field.source === source,
  )?.id;
  if (!id || !source || !key || !related.value.some((item) => item.id === id))
    return;
  across.value = id;
  page.value = 0;
  try {
    details.value =
      id === source
        ? underlying.value
        : matchingRows(props.snapshot, props.definition, id, [
            { field: key, indices: underlying.value.map((item) => item.index) },
          ]);
  } catch {
    failure.value = true;
  }
};
const page = ref(0),
  limit = 20;
const detailsOpen = ref(false);
const failure = ref(false);
const fields = computed(() =>
  props.definition.fields.filter(
    (item) => item.source === details.value[0]?.source,
  ),
);
const close = () => {
  detailsOpen.value = false;
  details.value = [];
  underlying.value = [];
  across.value = "";
  failure.value = false;
  page.value = 0;
};
const views = shallowRef<{ widget: Widget; result: PivotResult | null }[]>([]);
watch(
  () => [props.snapshot, props.definition, props.external, filters.value],
  async (_, previous, onCleanup) => {
    close();
    const batch = new AbortController();
    onCleanup(() => batch.abort());
    if (previous?.[0] !== props.snapshot) views.value = [];
    const next = await evaluateViews(
      engine,
      props.definition,
      props.snapshot,
      [...filters.value, ...props.external],
      batch.signal,
    );
    if (next && !batch.signal.aborted) views.value = next;
  },
  { immediate: true },
);
onBeforeUnmount(() => engine.clear());
const select = (widget: Widget, items: AnalyticsFilter[]) => {
  if (widget.mode === "independent") return;
  if (!items.length) {
    filters.value = filters.value.filter((item) => item.origin !== widget.id);
    return;
  }
  const mode =
    props.intent === "scope" ||
    props.intent === "highlight" ||
    props.intent === "compare" ||
    props.intent === "filter"
      ? props.intent
      : (widget.mode ?? "filter");
  filters.value = changeSelection(filters.value, items, widget.id, mode);
};
const inspect = (result: PivotResult | null, cell: PivotCell) => {
  if (!result) return;
  close();
  try {
    details.value = engine.drill(result, cell);
    underlying.value = details.value;
    across.value = underlying.value[0]?.source ?? "";
  } catch {
    failure.value = true;
  }
  detailsOpen.value = true;
};
const revise = (widgets: Widget[]) =>
  emit("revise", { ...props.definition, widgets });
const update = (widget: Widget) =>
  revise(
    props.definition.widgets.map((item) =>
      item.id === widget.id ? widget : item,
    ),
  );
const remove = (id: string) => {
  filters.value = filters.value.filter((item) => item.origin !== id);
  revise(props.definition.widgets.filter((item) => item.id !== id));
};
const move = (index: number, delta: number) => {
  const widgets = [...props.definition.widgets];
  const item = widgets.splice(index, 1)[0];
  if (item) {
    widgets.splice(index + delta, 0, item);
    revise(widgets);
  }
};
const levels = (widget: Widget) =>
  [...widget.rows, ...widget.columns].flatMap((field) => {
    const label = props.definition.fields.find(
      (item) => item.id === field,
    )?.label;
    return ([1, -1] as const).flatMap((direction) => {
      const next = refineAxes(props.definition, widget, field, direction);
      return next
        ? [
            {
              id: field + direction,
              label: t(direction === 1 ? "analytics.down" : "analytics.up", {
                label,
              }),
              next,
              direction,
            },
          ]
        : [];
    });
  });
const changeLevel = (widget: Widget, next: Widget, direction: 1 | -1) => {
  if (direction === -1) {
    const parent = [...next.rows, ...next.columns].find(
      (key) => ![...widget.rows, ...widget.columns].includes(key),
    );
    filters.value = filters.value.filter(
      (item) =>
        item.origin !== widget.id ||
        item.field !== parent ||
        item.mode !== "filter",
    );
  }
  update(next);
};
const drill = (widget: Widget, result: PivotResult | null, cell: PivotCell) => {
  if (!result) return;
  const path = [
    ...(result.rows.find((item) => item.key === cell.row)?.path ?? []),
    ...(result.columns.find((item) => item.key === cell.column)?.path ?? []),
  ];
  for (const item of path.toReversed()) {
    const next = refineAxes(props.definition, widget, item.field, 1);
    if (!next || widget.mode === "independent") continue;
    filters.value = changeSelection(
      filters.value,
      path.map((item) => ({ field: item.field, values: [item.value] })),
      widget.id,
      "filter",
    );
    update(next);
    return;
  }
  inspect(result, cell);
};
</script>
<template>
  <div class="grid min-w-0 grid-cols-12 items-start gap-4">
    <article
      v-for="({ widget, result }, index) in views"
      :key="widget.id"
      :data-analytics-widget="widget.id"
      :aria-label="widget.title"
      class="analytics-panel cds--layer-one col-span-full grid min-w-0 gap-4 bg-layer p-4"
      :style="{ '--span': widget.width ?? 6 }"
    >
      <header class="flex flex-wrap items-start justify-between gap-2">
        <h2 class="ui-heading-section break-words">{{ widget.title }}</h2>
        <UiBadge v-if="widget.mode === 'independent'">{{
          t("analytics.independent")
        }}</UiBadge>
        <div v-if="editing" class="flex flex-wrap gap-1">
          <UiButton
            variant="ghost"
            size="sm"
            :disabled="index === 0"
            :aria-label="t('analytics.earlier', { label: widget.title })"
            @click="move(index, -1)"
            >↑</UiButton
          >
          <UiButton
            variant="ghost"
            size="sm"
            :disabled="index === views.length - 1"
            :aria-label="t('analytics.later', { label: widget.title })"
            @click="move(index, 1)"
            >↓</UiButton
          >
          <UiButton
            variant="secondary"
            size="sm"
            @click="emit('configure', widget)"
            >{{ t("analytics.configure", { label: widget.title }) }}</UiButton
          >
          <UiButton
            variant="ghost"
            size="sm"
            :disabled="views.length === 1"
            @click="remove(widget.id)"
            >{{ t("analytics.remove", { label: widget.title }) }}</UiButton
          >
        </div>
      </header>
      <div v-if="levels(widget).length" class="flex flex-wrap gap-1">
        <UiButton
          v-for="level in levels(widget)"
          :key="level.id"
          size="sm"
          variant="ghost"
          @click="changeLevel(widget, level.next, level.direction)"
          >{{ level.label }}</UiButton
        >
      </div>
      <div v-if="result" class="min-w-0 overflow-auto">
        <AnalyticsVisualizationPanel
          :widget="widget"
          :definition="definition"
          :filters="filters"
          :result="result"
          @select="select(widget, $event)"
          @inspect="inspect(result, $event)"
          @drill="drill(widget, result, $event)"
        />
      </div>
      <UiAlert v-else tone="warning">{{ t("analytics.queryFailed") }}</UiAlert>
    </article>
  </div>
  <UiDialog
    v-if="detailsOpen"
    :open="detailsOpen"
    presentation="tearsheet"
    :title="t('analytics.visual.inspect')"
    :close-label="t('ui.actions.close')"
    @close="close"
  >
    <div class="grid min-w-0 gap-4 p-4">
      <p v-if="failure">{{ t("analytics.queryFailed") }}</p>
      <template v-else>
        <UiSelect
          v-if="related.length > 1"
          :model-value="across"
          :label="t('analytics.across')"
          :options="
            related.map((item) => ({ label: item.label, value: item.id }))
          "
          @update:model-value="navigate"
        />
        <p>{{ t("analytics.visual.records", { n: details.length }) }}</p>
        <div
          class="overflow-auto"
          role="region"
          :aria-label="t('analytics.visual.inspect')"
          tabindex="0"
        >
          <table class="cds--data-table">
            <thead>
              <tr>
                <th v-for="field in fields" :key="field.id" scope="col">
                  {{ field.label }} {{ field.unit }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in details.slice(page * limit, (page + 1) * limit)"
                :key="row.id"
              >
                <td v-for="field in fields" :key="field.id">
                  {{ row.values[field.id] ?? t("analytics.visual.missing") }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="flex gap-2">
          <UiButton variant="ghost" :disabled="page === 0" @click="page--">{{
            t("analytics.visual.previous")
          }}</UiButton>
          <UiButton
            variant="ghost"
            :disabled="(page + 1) * limit >= details.length"
            @click="page++"
            >{{ t("analytics.visual.next") }}</UiButton
          >
        </div>
      </template>
    </div>
  </UiDialog>
</template>
<style scoped>
@media (min-width: 66rem) {
  .analytics-panel {
    grid-column: span var(--span);
  }
}
</style>
