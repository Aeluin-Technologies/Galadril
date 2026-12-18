<script setup lang="ts">
import type { PartitionReport } from "~/utils/partition";
import type { ResultTables } from "~/utils/result-tables";
import type { Dashboard } from "~/utils/analytics/index";
import { reportDashboard, scenarioAxes } from "~/utils/boards/process";
const props = defineProps<{
  pipeline: string;
  step: string;
  report: PartitionReport;
  tables: ResultTables;
}>();
const emit = defineEmits<{ denied: [] }>();
const { t, te } = useI18n();
const api = useAnalyticalApi();
const table = ref("scenario_outcomes");
const rows = computed(
  () =>
    props.report.decision?.evaluation?.predictions.map(
      ({
        node,
        depth,
        arm,
        count,
        mean,
        forecast,
        bias,
        mae,
        rmse,
        frequency,
      }) => ({
        node,
        depth,
        arm,
        count,
        mean,
        forecast,
        bias,
        mae,
        rmse,
        frequency,
      }),
    ) ?? [],
);
const tables = computed<ResultTables>(() => ({
  ...props.tables,
  decision_metrics: rows.value,
}));
const options = computed(() =>
  [...scenarioAxes.keys(), "decision_metrics"]
    .filter((name) => tables.value[name]?.length)
    .map((value) => ({ value, label: t("scenario." + value) })),
);
const saved = shallowRef<Dashboard>();
const busy = ref(false);
let active = true;
onBeforeUnmount(() => {
  active = false;
});
watch(table, () => {
  saved.value = undefined;
});
const save = async () => {
  if (busy.value) return;
  busy.value = true;
  try {
    const { revision, run } = props.report;
    const definition = reportDashboard(
      { pipeline: props.pipeline, step: props.step, revision, run },
      table.value,
      tables.value[table.value] ?? [],
      t("scenario." + table.value) + " · " + run.slice(0, 8),
      (key) =>
        key === "depth"
          ? t("scenario.scope")
          : te("scenario." + key)
            ? t("scenario." + key)
            : key,
    );
    const created = await api.save(
      "board_" + crypto.randomUUID().replaceAll("-", ""),
      definition,
      false,
      null,
    );
    if (active) saved.value = created;
  } catch {
    if (active) emit("denied");
  } finally {
    busy.value = false;
  }
};
</script>
<template>
  <div v-if="report.run" class="grid min-w-0 items-end gap-3 sm:grid-cols-2">
    <UiSelect
      v-model="table"
      :options="options"
      :label="t('scenario.table')"
      :disabled="busy"
    />
    <NuxtLink
      v-if="saved"
      class="underline"
      :to="{
        path: '/analytics',
        query: { id: saved.id, revision: saved.revision },
      }"
      >{{ t("process.open") }}</NuxtLink
    >
    <UiButton v-else variant="secondary" :disabled="busy" :action="save">{{
      t("process.save")
    }}</UiButton>
    <p class="text-sm break-all text-muted sm:col-span-2">
      {{ t("scenario.share") }} · {{ "@table." + table }}
    </p>
  </div>
</template>
