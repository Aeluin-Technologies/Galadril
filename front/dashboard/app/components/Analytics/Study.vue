<script setup lang="ts">
import {
  materialize,
  type Definition,
  type Snapshot,
  type AnalyticsFilter,
} from "~/utils/analytics/index";
import { studyRows } from "~/utils/boards/study";
import { visiblePage } from "~/utils/analyticsVisual";
import Pager from "./Visualization/Pager.vue";

const props = defineProps<{
  definition: Definition;
  snapshot: Snapshot;
  filters: AnalyticsFilter[];
}>();
const { t } = useI18n();
const page = ref(0),
  size = 20;
const active = ref<number | null>(null);
const graph = ref(""),
  kind = ref(""),
  scale = ref("");
const records = computed(() => {
  try {
    const indices = materialize(
      props.snapshot,
      props.definition,
      props.filters.filter((f) => f.mode === "filter" || f.mode === "scope"),
    );
    return studyRows(props.snapshot, indices.study ?? []);
  } catch {
    return undefined;
  }
});
const choices = (column: "graph" | "kind" | "scale") =>
  computed(() => [
    { value: "", label: t("study.all") },
    ...Array.from(
      new Set(records.value?.map((row) => row[column]).filter(Boolean)),
      (value) => ({ value, label: value }),
    ),
  ]);
const models = choices("graph"),
  kinds = choices("kind"),
  scales = choices("scale");
const scope = computed(
  () =>
    records.value?.filter(
      (row) =>
        (!graph.value || row.graph === graph.value) &&
        (!scale.value || row.scale === scale.value),
    ) ?? [],
);
const edges = computed(() => {
  const hypotheses = scope.value.filter(
    (row) => row.kind === "hypothesis" && row.source && row.target,
  );
  if (new Set(hypotheses.map((row) => row.graph)).size > 1) return undefined;
  const pairs = new Map<
    string,
    { source: string; target: string; count: number }
  >();
  for (const { source, target } of hypotheses)
    pairs.set(JSON.stringify([source, target]), { source, target, count: 1 });
  return [...pairs.values()];
});
const rows = computed(() => {
  const edge = active.value === null ? undefined : edges.value?.[active.value];
  return scope.value.filter(
    (row) =>
      (!kind.value || row.kind === kind.value) &&
      (!edge || (row.source === edge.source && row.target === edge.target)),
  );
});
const visible = computed(() => visiblePage(rows.value, page.value, size));
watch(edges, () => {
  active.value = null;
});
watch(rows, () => {
  page.value = 0;
});
watch(
  () => props.snapshot.snapshot,
  () => {
    graph.value = kind.value = scale.value = "";
  },
);
const columns = [
  "graph",
  "kind",
  "status",
  "source",
  "target",
  "value",
  "lower",
  "upper",
  "probability",
  "lag",
  "scale",
  "samples",
  "method",
  "detail",
] as const;
</script>
<template>
  <section class="grid min-w-0 gap-4 bg-layer p-4" data-study>
    <h2 class="ui-heading-section">{{ t("study.title") }}</h2>
    <UiAlert v-if="!records" tone="danger">{{
      t("analytics.invalid")
    }}</UiAlert>
    <template v-else>
      <p class="text-sm break-all">
        {{ snapshot.sources.study?.ids[0] }} · {{ t("study.run") }} ·
        {{ records[0]?.run }}
      </p>
      <div class="grid gap-3 md:grid-cols-3">
        <UiSelect v-model="graph" :options="models" :label="t('study.graph')" />
        <UiSelect v-model="scale" :options="scales" :label="t('study.scale')" />
        <UiSelect v-model="kind" :options="kinds" :label="t('study.kind')" />
      </div>
      <p v-if="!edges" role="status">{{ t("study.choose") }}</p>
      <PipelineProcessFlow
        v-else-if="edges.length"
        v-model="active"
        :rows="edges"
        :parallel="false"
        hypothesis
      />
      <p class="text-sm text-muted">{{ t("study.interpret") }}</p>
      <p v-if="!rows.length" role="status">{{ t("study.empty") }}</p>
      <template v-else>
        <Pager
          :label="t('study.records')"
          :size="size"
          :total="rows.length"
          :index="visible.index"
          @page="page = $event"
        />
        <div
          class="overflow-x-auto"
          role="region"
          :aria-label="t('study.records')"
          tabindex="0"
        >
          <UiTable>
            <caption class="sr-only">
              {{
                t("study.records")
              }}
            </caption>
            <thead>
              <tr>
                <th v-for="column in columns" :key="column" scope="col">
                  {{ t("study." + column) }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in visible.items" :key="row.index">
                <td
                  v-for="column in columns"
                  :key="column"
                  class="min-w-24 max-w-sm break-words"
                >
                  {{ row[column] ?? t("analytics.visual.unavailable") }}
                </td>
              </tr>
            </tbody>
          </UiTable>
        </div>
      </template>
    </template>
  </section>
</template>
