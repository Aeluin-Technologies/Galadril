<script setup lang="ts">
import type { PartitionReport } from "~/utils/partition";
import type { ResultRow } from "~/utils/result-tables";
import { saveState, type Dashboard } from "~/utils/analytics/index";
import {
  processAxes,
  reportDashboard,
  compareRows,
} from "~/utils/boards/process";

const props = defineProps<{
  pipeline: string;
  step: string;
  report: PartitionReport;
  reports: PartitionReport[];
}>();
const emit = defineEmits<{ denied: [] }>();
const { t, te } = useI18n();
const api = useAnalyticalApi();
const scope = ref("");
const scopes = computed(() =>
  props.report.nodes.filter(
    (node) => node.parent && Object.keys(node.tables).length,
  ),
);
const evidence = (entry: PartitionReport) =>
  scope.value
    ? entry.nodes.find((node) => node.key === scope.value)?.tables
    : entry.tables;
const tables = computed(() =>
  [...processAxes.keys()].filter(
    (name) => evidence(props.report)?.[name]?.length,
  ),
);
const table = ref(tables.value[0] ?? "");
const baseline = ref("");
const search = ref("");
const selected = ref<number | null>(null);
const loading = ref(false);
const saved = shallowRef<Dashboard>();
const caption = (key: string) =>
  te("process.fields." + key) ? t("process.fields." + key) : key;
const rows = computed(() => evidence(props.report)?.[table.value] ?? []);
const candidates = computed(() =>
  props.reports.filter(
    (entry) =>
      entry.run &&
      entry.run !== props.report.run &&
      entry.revision === props.report.revision &&
      entry.generation === props.report.generation &&
      entry.model === props.report.model &&
      entry.version === props.report.version &&
      evidence(entry)?.[table.value],
  ),
);
const reference = computed(() => {
  const other = candidates.value.find((entry) => entry.run === baseline.value);
  return other ? (evidence(other)?.[table.value] ?? []) : [];
});
const columns = computed(() => [
  ...new Set([
    ...Object.keys(rows.value[0] ?? {}),
    ...Object.keys(reference.value[0] ?? {}),
  ]),
]);
const matches = (row?: ResultRow) =>
  !!row &&
  Object.values(row).some((value) =>
    String(value)
      .toLocaleLowerCase()
      .includes(search.value.trim().toLocaleLowerCase()),
  );
const network = computed(() =>
  ["edges", "parallel", "states"].includes(table.value),
);
const filtered = computed(() => rows.value.filter(matches));
const edge = computed(() =>
  selected.value === null ? undefined : filtered.value[selected.value],
);
const pairs = computed(() =>
  compareRows(table.value, rows.value, reference.value).filter((item) =>
    edge.value
      ? item.current === edge.value
      : matches(item.current) || matches(item.reference),
  ),
);
const page = ref(0);
const limit = 20;
const details = computed(() =>
  pairs.value.slice(page.value * limit, (page.value + 1) * limit),
);
watch(scope, () => {
  if (!tables.value.includes(table.value)) table.value = tables.value[0] ?? "";
});
watch([table, scope], () => {
  baseline.value = "";
  search.value = "";
  selected.value = null;
});
watch(search, () => {
  selected.value = null;
});
watch([scope, table, selected, search, baseline], () => {
  saved.value = undefined;
  page.value = 0;
});
let epoch = 0;
onBeforeUnmount(() => {
  epoch++;
});
const save = async () => {
  if (loading.value) return;
  loading.value = true;
  const token = ++epoch;
  try {
    const { revision, run } = props.report;
    const definition = reportDashboard(
      { pipeline: props.pipeline, step: props.step, revision, run },
      table.value,
      rows.value,
      t("process." + table.value) + " · " + run.slice(0, 8),
      caption,
      scope.value,
    );
    const target = edge.value;
    if (target) {
      const snapshot = await api.load(definition);
      if (token !== epoch) return;
      definition.state = saveState(
        snapshot,
        definition,
        ["source", "target"].map((field) => ({
          field,
          values: [String(target[field])],
          origin: "flow",
          mode: "filter",
        })),
        [],
      );
    }
    const created = await api.save(
      "board_" + crypto.randomUUID().replaceAll("-", ""),
      definition,
      false,
      null,
    );
    if (token === epoch) saved.value = created;
  } catch {
    if (token === epoch) emit("denied");
  } finally {
    loading.value = false;
  }
};
</script>
<template>
  <section
    v-if="tables.length"
    data-process-report
    class="grid min-w-0 gap-3 border-t border-layer-border pt-3"
  >
    <h3 class="ui-heading-section">{{ t("process.title") }}</h3>
    <p class="text-sm text-muted">{{ t("process.scope") }}</p>
    <fieldset :disabled="loading" class="grid min-w-0 gap-3">
      <UiSelect
        v-if="scopes.length"
        v-model="scope"
        :label="t('process.partition')"
        :options="[
          { value: '', label: t('process.root') },
          ...scopes.map((node) => ({
            value: node.key,
            label:
              node.label + ' · ' + node.size + ' · ' + node.key.slice(0, 8),
          })),
        ]"
      />
      <UiSelect
        v-model="table"
        :label="t('process.view')"
        :options="
          tables.map((value) => ({ value, label: t('process.' + value) }))
        "
      />
      <UiSelect
        v-if="candidates.length"
        v-model="baseline"
        :label="t('process.compare')"
        :options="[
          { value: '', label: t('process.none') },
          ...candidates.map((entry) => ({
            value: entry.run,
            label: entry.run.slice(0, 12) + ' · ' + entry.data.slice(0, 10),
          })),
        ]"
      />
      <UiInput v-model="search" type="search" :label="t('process.find')" />
      <PipelineProcessFlow
        v-if="network && filtered.length"
        v-model="selected"
        :rows="filtered"
        :parallel="table === 'parallel'"
      />
      <p role="status">
        {{ t("analytics.visual.records", { n: pairs.length }) }}
      </p>
      <div class="overflow-x-auto">
        <UiTable data-process-rows>
          <caption class="text-start">
            {{
              t("process." + table)
            }}
            ·
            {{
              report.run.slice(0, 12)
            }}
          </caption>
          <thead>
            <tr>
              <th v-for="column in columns" :key="column" scope="col">
                {{ caption(column) }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(pair, index) in details" :key="index">
              <td v-for="column in columns" :key="column">
                <div class="min-w-20 break-all">
                  {{ pair.current?.[column] ?? "—" }}
                </div>
                <div v-if="baseline" class="text-sm break-all text-muted">
                  {{ t("analytics.visual.baseline") }} ·
                  {{ pair.reference?.[column] ?? "—" }}
                </div>
              </td>
            </tr>
          </tbody>
        </UiTable>
      </div>
      <div v-if="pairs.length > limit" class="flex flex-wrap gap-2">
        <UiButton variant="ghost" :disabled="!page" @click="page--">{{
          t("process.back")
        }}</UiButton>
        <UiButton
          variant="ghost"
          :disabled="(page + 1) * limit >= pairs.length"
          @click="page++"
          >{{ t("process.next") }}</UiButton
        >
      </div>
      <template v-if="report.run && !report.scenario">
        <p class="text-sm text-muted">{{ t("process.saveHelp") }}</p>
        <NuxtLink
          v-if="saved"
          class="underline"
          :to="{
            path: '/analytics',
            query: { id: saved.id, revision: saved.revision },
          }"
          >{{ t("process.open") }}</NuxtLink
        >
        <UiButton v-else variant="secondary" :action="save">{{
          t("process.save")
        }}</UiButton>
      </template>
    </fieldset>
  </section>
</template>
