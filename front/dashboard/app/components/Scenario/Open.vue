<script setup lang="ts">
import { parseReport, type PartitionReport } from "~/utils/partition";
const { t } = useI18n();
const catalog = usePipelineCatalog();
const pipeline = ref("");
const step = ref("");
const run = ref("");
const reports = shallowRef<PartitionReport[]>([]);
const status = ref("");
let epoch = 0;
const caption = (report: PartitionReport) => {
  const search = report.scenario?.optimization;
  return [
    ...(report.decision
      ? [
          t("decision.title"),
          report.decision.protocol.population,
          t("decision." + report.decision.phase),
          String(report.decision.sequence),
        ]
      : []),
    ...(search
      ? [t("optimization.title"), t("optimization." + search.status)]
      : []),
    report.scenario?.plan.variants.map((item) => item.name).join(", "),
    report.run,
  ].join(" · ");
};
const clear = () => {
  epoch++;
  catalog.cancel();
  reports.value = [];
  status.value = "";
};
watch([pipeline, step, run], clear);
onBeforeUnmount(clear);
const lookup = async () => {
  clear();
  const ticket = epoch;
  status.value = "loading";
  try {
    const rows = await catalog.partitionReports(
      pipeline.value,
      step.value,
      run.value,
    );
    if (ticket !== epoch) return;
    reports.value = rows
      .map((raw) => parseReport(raw, pipeline.value, step.value))
      .filter(
        (report) =>
          report.scenario &&
          report.run &&
          (!run.value || report.run === run.value),
      );
    status.value = reports.value.length ? "" : "empty";
  } catch {
    if (ticket === epoch) status.value = "failed";
  }
};
</script>
<template>
  <details class="bg-layer p-4">
    <summary class="cursor-pointer ui-heading-section">
      <span>{{ t("scenario.title") }}</span> ·
      <span>{{ t("optimization.title") }}</span> ·
      <span>{{ t("decision.title") }}</span>
    </summary>
    <p class="mt-3">{{ t("scenario.find") }}</p>
    <p class="mt-2 text-sm">{{ t("optimization.find") }}</p>
    <p class="mt-2 text-sm">{{ t("decision.find") }}</p>
    <div class="mt-4 grid items-end gap-3 md:grid-cols-2">
      <UiInput
        v-model="pipeline"
        :label="t('pipeline.partition.input_pipeline')"
        required
      />
      <UiInput
        v-model="step"
        :label="t('pipeline.partition.input_step')"
        required
      />
      <UiInput v-model="run" :label="t('scenario.optional')" />
      <UiButton
        :action="lookup"
        :disabled="
          !pipeline ||
          !step ||
          status === 'loading' ||
          (!!run && !/^[a-f0-9]{64}$/.test(run))
        "
        >{{ t("scenario.lookup") }}</UiButton
      >
    </div>
    <p v-if="status" role="status">{{ t("pipeline.partition." + status) }}</p>
    <ul class="mt-3 space-y-2">
      <li v-for="report in reports" :key="report.run">
        <NuxtLink
          class="break-all underline"
          :to="{
            path: '/analytics',
            query: { pipeline, step, run: report.run },
          }"
          >{{ caption(report) }}</NuxtLink
        >
      </li>
    </ul>
  </details>
</template>
