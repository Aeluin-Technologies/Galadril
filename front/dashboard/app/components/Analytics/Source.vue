<script setup lang="ts">
import type { Source, StoredSource, Field } from "~/utils/analytics/index";
import { selectorInput } from "~/utils/boards/authoring";
import { parseReport, type PartitionReport } from "~/utils/partition";

const source = defineModel<Source>({ required: true });
const fields = defineModel<Field[]>("fields", { required: true });
const { t } = useI18n();
const input = computed(() => source.value.input);
const choices: StoredSource["kind"][] = [
  "events",
  "history",
  "instances",
  "pipeline",
  "causal",
];
const dimensions = computed(() => {
  const candidates = fields.value.filter(
    (item) => item.source === source.value.id,
  );
  const aliases = input.value.fields.map((selector) => selector.split("=")[0]);
  const pending = candidates.filter((item) => !aliases.includes(item.id));
  return aliases.flatMap((id) => {
    const match = id
      ? candidates.find((item) => item.id === id)
      : pending.shift();
    return match ? [match] : [];
  });
});
const names = computed(() =>
  input.value.fields.map((selector) => selector.split("=").at(-1) ?? ""),
);
const map = (at: number, name: string) => {
  const field = dimensions.value[at];
  if (field) input.value.fields[at] = field.id + "=" + name.trim();
};
const add = () => {
  let n = fields.value.length + 1;
  while (fields.value.some((item) => item.id === "field_" + n)) n++;
  fields.value.push({
    id: "field_" + n,
    label: "",
    source: source.value.id,
    kind: "text",
  });
  input.value.fields.push("");
};
const remove = (field: Field, i: number) => {
  fields.value = fields.value.filter((item) => item !== field);
  input.value.fields.splice(i, 1);
};
const kinds: Field["kind"][] = [
  "text",
  "integer",
  "decimal",
  "timestamp",
  "boolean",
  "relation",
];
const ids = computed({
  get: () => ("ids" in input.value ? input.value.ids.join(",") : ""),
  set: (value: string) => {
    if ("ids" in input.value)
      input.value.ids = value.split(",").map((item) => item.trim());
  },
});
const catalog = usePipelineCatalog();
const reports = shallowRef<PartitionReport[]>([]);
const selectedReport = computed(() => {
  const current = input.value;
  return current.kind === "pipeline"
    ? reports.value.find((item) => item.run === current.run)
    : undefined;
});
const status = ref("");
let epoch = 0;
watch(
  () => [
    input.value.kind,
    input.value.kind === "pipeline" ? input.value.pipeline : "",
    input.value.kind === "pipeline" ? input.value.step : "",
  ],
  () => {
    epoch++;
    catalog.cancel();
    reports.value = [];
    status.value = "";
  },
);
const lookup = async () => {
  if (input.value.kind !== "pipeline") return;
  const { pipeline, step } = input.value;
  const token = ++epoch;
  try {
    const rows = await catalog.partitionReports(pipeline, step);
    if (token !== epoch) return;
    reports.value = rows
      .map((raw) => parseReport(raw, pipeline, step))
      .filter((item) => !!item.run);
    status.value = reports.value.length ? "" : "empty";
  } catch {
    if (token === epoch) status.value = "failed";
  }
};
</script>
<template>
  <div class="grid min-w-0 gap-4">
    <div class="grid gap-3 md:grid-cols-3">
      <UiInput v-model="source.label" :label="t('analytics.source')" required />
      <UiSelect
        :label="t('analytics.sourceKind')"
        :model-value="input.kind"
        :options="
          choices.map((value) => ({ value, label: t('analytics.' + value) }))
        "
        @update:model-value="
          source.input = selectorInput($event ?? 'events', input.fields)
        "
      />
      <UiInput
        v-model="source.grain"
        :label="t('analytics.grain')"
        :help="t('analytics.grainHelp')"
        required
      />
      <template v-if="input.kind === 'pipeline'">
        <UiInput
          v-model="input.pipeline"
          :label="t('pipeline.partition.input_pipeline')"
          required
        />
        <UiInput
          v-model="input.step"
          :label="t('pipeline.partition.input_step')"
          required
        />
        <UiButton
          variant="secondary"
          :disabled="!input.step || !input.pipeline"
          :action="lookup"
          >{{ t("analytics.results") }}</UiButton
        >
        <p v-if="status" role="status">{{ t("analytics." + status) }}</p>
        <UiSelect
          v-if="reports.length"
          v-model="input.run"
          :label="t('analytics.result')"
          :options="
            reports.map((item) => ({
              value: item.run,
              label: [item.model, item.version, item.run.slice(0, 8)].join(
                ' · ',
              ),
            }))
          "
        />
        <UiInput
          v-model="input.run"
          :label="t('pipeline.partition.input_run')"
          required
        />
        <template v-if="selectedReport?.scenario">
          <NuxtLink
            class="underline"
            :to="{
              path: '/analytics',
              query: {
                pipeline: input.pipeline,
                step: input.step,
                run: input.run,
              },
            }"
            >{{ t("scenario.title") }}</NuxtLink
          >
          <p
            v-for="(rows, table) in selectedReport.scenario.tables"
            :key="table"
            class="text-sm text-muted break-all"
          >
            {{ "@table." + table }} ·
            {{ Object.keys(rows[0] ?? {}).join(", ") }}
          </p>
        </template>
        <p v-else class="text-sm text-muted break-all">
          {{ selectedReport?.aggregate.map((item) => item.label).join(", ") }}
        </p>
      </template>
      <template v-else>
        <UiInput
          v-model="ids"
          :label="t('pipeline.partition.input_ids')"
          required
        />
        <template v-if="input.kind === 'instances'">
          <UiInput
            v-for="key in [
              'capability_id',
              'version',
              'revision',
              'workspace_id',
            ] as const"
            :key="key"
            v-model="input.installation[key]"
            :label="t('pipeline.partition.input_' + key)"
            required
          />
        </template>
        <UiInput
          v-else-if="input.kind === 'causal'"
          :model-value="input.run ?? ''"
          :label="t('study.pin')"
          :help="t('study.pinHelp')"
          @update:model-value="
            $event ? (input.run = $event.trim()) : delete input.run
          "
        />
        <template v-else>
          <UiInput
            v-model="input.start_ms"
            type="number"
            :label="t('pipeline.partition.input_start')"
            required
          />
          <UiInput
            v-model="input.end_ms"
            type="number"
            :label="t('pipeline.partition.input_end')"
            required
          />
        </template>
      </template>
    </div>
    <details>
      <summary class="cursor-pointer">{{ t("analytics.pin") }}</summary>
      <div class="mt-2 grid gap-3 md:grid-cols-2">
        <UiInput
          :model-value="input.symbol ?? ''"
          :label="t('analytics.symbol')"
          @update:model-value="
            $event ? (input.symbol = $event) : delete input.symbol
          "
        />
        <UiInput
          :model-value="input.revision ?? ''"
          :label="t('analytics.revision')"
          @update:model-value="
            $event ? (input.revision = $event) : delete input.revision
          "
        />
      </div>
    </details>
    <div>
      <h3 class="ui-heading-section">{{ t("analytics.fields") }}</h3>
      <p class="text-sm text-muted">{{ t("analytics.fieldsHelp") }}</p>
    </div>
    <section
      v-for="(field, i) in dimensions"
      :key="field.id"
      class="grid min-w-0 items-end gap-3 border-t border-layer-border pt-3 md:grid-cols-3"
    >
      <UiInput
        :model-value="names[i] ?? ''"
        required
        :label="t('analytics.property')"
        @update:model-value="map(i, $event ?? '')"
      />
      <UiInput v-model="field.label" required :label="t('analytics.label')" />
      <UiSelect
        v-model="field.kind"
        :label="t('analytics.kind')"
        :options="
          kinds.map((value) => ({ value, label: t('analytics.' + value) }))
        "
      />
      <UiInput
        :model-value="field.unit ?? ''"
        :label="t('analytics.unit')"
        @update:model-value="$event ? (field.unit = $event) : delete field.unit"
      />
      <UiInput
        :model-value="field.semantic ?? ''"
        :label="t('analytics.semantic')"
        @update:model-value="
          $event ? (field.semantic = $event) : delete field.semantic
        "
      />
      <UiCheckbox
        v-if="field.kind === 'relation'"
        v-model="field.many"
        :label="t('analytics.many')"
      />
      <UiButton
        variant="ghost"
        :disabled="dimensions.length === 1"
        @click="remove(field, i)"
        >{{ t("analytics.remove", { label: field.label }) }}</UiButton
      >
    </section>
    <UiButton
      variant="secondary"
      :disabled="dimensions.length >= 32 || fields.length >= 96"
      @click="add"
      >{{ t("analytics.addField") }}</UiButton
    >
  </div>
</template>
