<script setup lang="ts">
import type {
  AnalyticsFilter,
  PivotAxis,
  PivotLevel,
  PivotResult,
} from "~/utils/analytics/index.ts";
import { visiblePage } from "~/utils/analyticsVisual.ts";
import Pager from "./Pager.vue";

const props = defineProps<{
  rows: readonly PivotAxis[];
  caption: (part: PivotLevel) => string;
  result: PivotResult;
  criteria?: AnalyticsFilter;
}>();
const emit = defineEmits<{ select: [filters: AnalyticsFilter[]] }>();
const { t } = useI18n();
const page = ref(0);
const size = 12;
const chosen = ref(new Set<string>());
const counts = computed(() => {
  const first = props.result.measures[0]?.id;
  return new Map(
    props.result.cells
      .filter((cell) => cell.measure === first && cell.column === "[]")
      .map((cell) => [cell.row, cell]),
  );
});
const entries = computed(() =>
  props.rows.flatMap((row) => {
    const member = row.path[0];
    return member
      ? [{ key: row.key, member, cell: counts.value.get(row.key) }]
      : [];
  }),
);
watch(
  () => props.criteria,
  (criteria) => {
    const values = new Set(criteria?.values);
    chosen.value = new Set(
      entries.value
        .filter((item) => values.has(item.member.value))
        .map((item) => item.key),
    );
  },
  { immediate: true },
);
const reset = () => {
  chosen.value.clear();
  if (props.criteria) emit("select", []);
};
const windowEntries = computed(() =>
  visiblePage(entries.value, page.value, size),
);
const toggle = (key: string, enabled: boolean) => {
  if (enabled) chosen.value.add(key);
  else chosen.value.delete(key);
};
const apply = () => {
  const selected = entries.value.filter((item) => chosen.value.has(item.key));
  const field = selected[0]?.member.field;
  if (field)
    emit("select", [
      { field, values: selected.map((item) => item.member.value) },
    ]);
};
</script>
<template>
  <div class="space-y-3">
    <ul class="grid gap-2">
      <li
        v-for="{ key, member, cell } in windowEntries.items"
        :key="key"
        class="flex flex-wrap items-center justify-between gap-2"
        :class="{ 'bg-primary-subtle': cell?.highlight }"
      >
        <UiCheckbox
          :label="caption(member)"
          :model-value="chosen.has(key)"
          @update:model-value="toggle(key, $event === true)"
        />
        <span v-if="cell" class="text-ui-meta text-muted tabular-nums">{{
          result.highlighting
            ? t("analytics.visual.highlights", {
                n: cell.highlight,
                total: cell.count,
              })
            : cell.count
        }}</span>
      </li>
    </ul>
    <Pager
      :label="t('analytics.visual.rows')"
      :size="size"
      :total="entries.length"
      :index="windowEntries.index"
      @page="page = $event"
    />
    <div class="flex flex-wrap gap-2">
      <UiButton
        variant="secondary"
        size="sm"
        :disabled="!chosen.size"
        @click="apply"
        >{{ t("analytics.visual.choose", { n: chosen.size }) }}</UiButton
      >
      <UiButton
        variant="ghost"
        size="sm"
        :disabled="!chosen.size && !criteria"
        @click="reset"
        >{{ t("analytics.visual.reset") }}</UiButton
      >
    </div>
  </div>
</template>
