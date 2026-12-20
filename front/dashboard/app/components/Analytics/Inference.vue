<script setup lang="ts">
import {
  materialize,
  type Definition,
  type AnalyticsFilter,
  type Snapshot,
} from "~/utils/analytics/index";
import { simulationProjection } from "~/utils/analytics/definition";
import type { PipelineSummary } from "~/utils/pipeline";
import { parseReport, type PartitionReport } from "~/utils/partition";

const props = defineProps<{
  snapshot: Snapshot;
  definition: Definition;
  filters: AnalyticsFilter[];
}>();
const emit = defineEmits<{ close: []; failed: [] }>();
const { t } = useI18n();
const catalog = usePipelineCatalog();
const api = useAnalyticalApi();
const inputs = computed(() =>
  props.definition.sources.filter((item) => item.input.kind !== "causal"),
);
const source = ref(inputs.value[0]?.id ?? "");
const isolated = computed(() =>
  inputs.value.some((item) => simulationProjection(item.input.fields)),
);
const indices = computed(() => {
  try {
    return (
      materialize(
        props.snapshot,
        props.definition,
        props.filters.filter(
          (item) => item.mode === "scope" || item.mode === "filter",
        ),
      )[source.value] ?? []
    );
  } catch {
    return [];
  }
});
const mapping = ref("");
const pipelines = shallowRef<PipelineSummary[]>([]);
const pipeline = ref("");
const deployed = computed(() =>
  pipelines.value.find((item) => item.pipeline_id === pipeline.value),
);
const steps = ref<
  {
    value: string;
    label: string;
    group: string;
    pattern: string;
    sourceId: string;
  }[]
>([]);
const step = ref("");
const target = computed(() =>
  steps.value.find((item) => item.value === step.value),
);
const filename = ref("partition.txt");
const status = ref("loading");
const report = shallowRef<PartitionReport>();
let epoch = 0;
onMounted(async () => {
  const token = ++epoch;
  try {
    const all = await catalog.browse();
    if (token !== epoch) return;
    pipelines.value = all.filter(
      (item) => item.lifecycle === "deployed" && item.published_revision_id,
    );
    status.value = pipelines.value.length ? "" : "empty";
  } catch {
    if (token === epoch) status.value = "failed";
  }
});
watch([pipeline, isolated], async () => {
  const token = ++epoch;
  steps.value = [];
  step.value = "";
  const revision = deployed.value?.published_revision_id;
  if (!revision) return;
  status.value = "loading";
  try {
    const result = await catalog.read(pipeline.value, revision);
    if (token !== epoch) return;
    steps.value = result.definition.pipeline.flatMap((item) => {
      const matches = result.definition.sources.filter((source) =>
        item.input_from.includes(source.id),
      );
      const [input] = matches;
      if (
        matches.length !== 1 ||
        !input ||
        item.type !== "inference" ||
        !item.params?.partition ||
        (isolated.value && !item.params.scenario)
      )
        return [];
      return [
        {
          value: item.step,
          label: [
            item.step,
            item.model,
            ...(item.params.scenario ? [t("scenario.title")] : []),
          ].join(" · "),
          sourceId: input.id,
          group: input.group_id || "default",
          pattern: input.match_pattern,
        },
      ];
    });
    status.value = steps.value.length ? "" : "empty";
  } catch {
    if (token === epoch) status.value = "failed";
  }
});
let timer: ReturnType<typeof setTimeout> | undefined;
const poll = async (token: number, request: string, attempt: number) => {
  try {
    const rows = await catalog.partitionReports(pipeline.value, step.value);
    if (token !== epoch) return;
    const match = rows
      .map((raw) => parseReport(raw, pipeline.value, step.value))
      .find(
        (item) =>
          item.request === request &&
          item.revision === deployed.value?.published_revision_id,
      );
    if (match) {
      catalog.processed(request);
      report.value = match;
      status.value = "received";
      return;
    }
    if (attempt < 20) {
      timer = setTimeout(
        () => {
          void poll(token, request, attempt + 1);
        },
        Math.min(8000, attempt * 1000),
      );
      return;
    }
  } catch {
    if (token !== epoch) return;
  }
  status.value = "delayed";
};
onBeforeUnmount(() => {
  epoch++;
  clearTimeout(timer);
});
const submit = async () => {
  const revision = deployed.value?.published_revision_id;
  const group = target.value?.group;
  const name = filename.value.trim();
  if (
    !revision ||
    !group ||
    !indices.value.length ||
    !name ||
    /[\\/]/.test(name)
  )
    return;
  const token = ++epoch;
  const fields = mapping.value
    .trim()
    .split(",")
    .map((key) => key.trim())
    .filter(Boolean);
  status.value = "sending";
  try {
    const inputs = await api.scope(props.definition, props.snapshot, [
      {
        source: source.value,
        indices: indices.value,
        ...(fields.length ? { fields } : {}),
      },
    ]);
    if (token !== epoch) return;
    const request = crypto.randomUUID();
    await catalog.submitPartition(
      name,
      group,
      JSON.stringify({
        galadril_partition: {
          pipeline: pipeline.value,
          step: step.value,
          revision,
          request_id: request,
          inputs,
          overrides: {},
        },
      }),
      {
        pipelineId: pipeline.value,
        revisionId: revision,
        sourceId: target.value?.sourceId,
        requestId: request,
      },
    );
    if (token !== epoch) return;
    status.value = "waiting";
    await poll(token, request, 1);
  } catch {
    if (token === epoch) emit("failed");
  }
};
const locked = computed(() =>
  ["sending", "waiting", "delayed", "received"].includes(status.value),
);
</script>
<template>
  <UiDialog
    open
    :title="t('analytics.inference')"
    :close-label="t('ui.actions.close')"
    @close="emit('close')"
  >
    <fieldset :disabled="locked" class="grid min-w-0 gap-3">
      <legend>{{ t("analytics.explicit") }}</legend>
      <p v-if="isolated">{{ t("scenario.compose") }}</p>
      <UiSelect
        v-model="source"
        :label="t('analytics.source')"
        :options="inputs.map((item) => ({ label: item.label, value: item.id }))"
      />
      <p class="break-all">
        {{ t("analytics.visual.records", { n: indices.length }) }} ·
        {{ snapshot.snapshot }}
      </p>
      <p class="text-sm break-all">
        {{
          definition.fields
            .filter((item) => item.source === source)
            .map((item) => item.label + " = " + item.id)
            .join(" · ")
        }}
      </p>
      <UiInput
        v-model="mapping"
        :label="t('analytics.mapping')"
        :help="t('analytics.mappingHelp')"
      />
      <UiSelect
        v-model="pipeline"
        :label="t('analytics.pipeline')"
        :options="
          pipelines.map((item) => ({
            value: item.pipeline_id,
            label: item.name,
          }))
        "
      />
      <UiSelect
        v-if="steps.length"
        v-model="step"
        :label="t('analytics.step')"
        :options="steps"
      />
      <UiInput
        v-model="filename"
        :label="t('pipeline.partition.filename')"
        :help="
          t('pipeline.partition.match', { pattern: target?.pattern ?? '—' })
        "
      />
    </fieldset>
    <p v-if="status" role="status">{{ t("pipeline.partition." + status) }}</p>
    <PipelinePartitionRun
      v-if="report?.run && !report.scenario && deployed?.published_revision_id"
      :pipeline="pipeline"
      :step="step"
      :revision="deployed.published_revision_id"
      :source-id="target?.sourceId"
      :pattern="target?.pattern"
      :group="target?.group"
      :report="report"
      replay-only
      @received="report = $event"
    />
    <PipelinePartitionExplorer
      v-if="report?.run"
      :pipeline="pipeline"
      :step="step"
      :run="report.run"
      :group="target?.group"
      :source-id="target?.sourceId"
      :pattern="target?.pattern"
      dashboard
    />
    <template #footer
      ><UiButton
        :disabled="!target || !filename.trim() || !indices.length || locked"
        :action="submit"
        >{{ t("pipeline.partition.submit") }}</UiButton
      ></template
    >
  </UiDialog>
</template>
