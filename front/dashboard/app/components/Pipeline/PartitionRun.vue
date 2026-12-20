<script setup lang="ts">
import {
  parseReport,
  refinePlan,
  replayReference,
  sourceReference,
  type PartitionReport,
} from "~/utils/partition";
import type { scenarioControl } from "~/utils/scenario";
import type { Json } from "~/utils/pipeline";
const props = defineProps<{
  pipeline: string;
  step: string;
  revision: string;
  group?: string;
  sourceId?: string;
  pattern?: string;
  report?: PartitionReport;
  replayOnly?: boolean;
  decision?: Record<string, unknown> | null;
  scenario?: ReturnType<typeof scenarioControl> | null;
}>();
const emit = defineEmits<{ received: [result: PartitionReport]; denied: [] }>();
const { t } = useI18n();
const catalog = usePipelineCatalog();
const details = useTemplateRef<HTMLDetailsElement>("details");
const groupId = ref(props.group || "default");
const isDecision = computed(() => props.decision !== undefined);
const isolated = computed(
  () => isDecision.value || props.scenario !== undefined,
);
const filename = ref(isDecision.value ? "decision.txt" : "partition.txt");
const kind = ref(props.replayOnly ? "replay" : "raw");
const inputs = ref<Record<string, Json>[]>([]);
const fields = ref<Record<string, string>>({});
const key = ref("");
const action = ref("split");
const targets = computed(
  () =>
    props.report?.nodes
      .filter((node) => node.decision !== "leaf")
      .map((node) => ({
        value: node.key,
        label:
          (node.label || t("pipeline.partition.root")) +
          " · " +
          node.key.slice(0, 8),
      })) ?? [],
);
const canReplay = computed(
  () =>
    !!props.report?.run &&
    props.report.revision === props.revision &&
    (!props.report.scenario || isolated.value),
);
watch(
  () => props.report,
  () => {
    key.value = targets.value[0]?.value ?? "";
    action.value = !isolated.value && targets.value.length ? "split" : "repeat";
    if (!props.replayOnly && kind.value === "replay" && !canReplay.value)
      kind.value = "raw";
  },
  { immediate: true },
);
const options = computed(() =>
  [
    "raw",
    "events",
    "history",
    "instances",
    "pipeline",
    ...(canReplay.value ? ["replay"] : []),
  ].map((value) => ({ value, label: t("pipeline.partition.source_" + value) })),
);
const selectors = computed(() => {
  switch (kind.value) {
    case "raw":
      return ["key"];
    case "pipeline":
      return ["pipeline", "step", "run", "fields"];
    case "instances":
      return [
        "capability_id",
        "version",
        "revision",
        "workspace_id",
        "ids",
        "fields",
      ];
    default:
      return ["ids", "start", "end", "fields"];
  }
});
const state = ref<
  "idle" | "invalid" | "sending" | "waiting" | "received" | "delayed" | "failed"
>("idle");
const busy = computed(
  () => state.value === "sending" || state.value === "waiting",
);
const prepare = (target: string) => {
  if (!canReplay.value || busy.value || !details.value) return;
  kind.value = "replay";
  action.value = "repeat";
  if (targets.value.some((option) => option.value === target))
    key.value = target;
  details.value.open = true;
  details.value.querySelector("summary")?.focus();
};
defineExpose({ prepare });
const add = () => {
  try {
    inputs.value.push(sourceReference({ ...fields.value, kind: kind.value }));
    fields.value = {};
    state.value = "idle";
  } catch {
    state.value = "invalid";
  }
};
let epoch = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
const clear = () => {
  epoch++;
  clearTimeout(timer);
  catalog.cancel();
  fields.value = {};
  inputs.value = [];
  state.value = "idle";
};
watch([() => props.pipeline, () => props.step, () => props.revision], clear);
onDeactivated(clear);
onMounted(() => window.addEventListener("pengolo-access-invalidated", clear));
onBeforeUnmount(() => {
  clear();
  window.removeEventListener("pengolo-access-invalidated", clear);
});

const poll = async (ticket: number, id: string, attempt: number) => {
  if (ticket !== epoch) return;
  try {
    const rows = await catalog.partitionReports(props.pipeline, props.step);
    if (ticket !== epoch) return;
    const match = rows
      .map((raw) => parseReport(raw, props.pipeline, props.step))
      .find((row) => row.request === id && row.revision === props.revision);
    if (match) {
      if (
        isolated.value &&
        (!match.scenario ||
          !!match.decision !== isDecision.value ||
          (isDecision.value && match.parent !== props.report?.run) ||
          match.data !== props.report?.data ||
          match.scenario.reference !== props.report?.scenario?.reference)
      )
        throw new Error("INVALID_REPLAY");
      catalog.processed(id);
      state.value = "received";
      emit("received", match);
      return;
    }
    if (attempt >= 30) {
      state.value = "delayed";
      return;
    }
    timer = setTimeout(
      () => {
        void poll(ticket, id, attempt + 1);
      },
      Math.min(10000, 1500 * attempt),
    );
  } catch {
    if (ticket === epoch) {
      if (isolated.value) emit("denied");
      else state.value = "delayed";
    }
  }
};

const submit = async () => {
  if (
    busy.value ||
    props.scenario === null ||
    props.decision === null ||
    (isDecision.value && (!props.replayOnly || props.scenario !== undefined))
  )
    return;
  const ticket = ++epoch;
  try {
    let overrides: Record<string, Json> = {};
    let sources = inputs.value;
    if (kind.value === "replay") {
      const report = props.report;
      const decision = action.value;
      if (
        !report ||
        !canReplay.value ||
        !(
          decision === "repeat" ||
          decision === "split" ||
          decision === "keep" ||
          decision === "merge"
        )
      )
        throw new Error("INVALID_REPLAY");
      sources = [replayReference(report, props.revision)];
      if (decision !== "repeat")
        overrides = refinePlan({}, report, key.value, decision).overrides;
    }
    const name = filename.value.trim(),
      group = groupId.value.trim();
    if (!sources.length || !name || !group || /[\\/]/.test(name))
      throw new Error("INVALID_INPUT");
    const id = crypto.randomUUID();
    const body = JSON.stringify({
      galadril_partition: {
        pipeline: props.pipeline,
        step: props.step,
        revision: props.revision,
        request_id: id,
        inputs: sources,
        ...(props.decision
          ? { decision: props.decision }
          : props.scenario
            ? { scenario: props.scenario }
            : { overrides }),
      },
    });
    if (isolated.value && new TextEncoder().encode(body).length > 32768)
      throw new Error("INVALID_INPUT");
    state.value = "sending";
    await catalog.submitPartition(
      name,
      group,
      body,
      isolated.value
        ? "scenario"
        : {
            pipelineId: props.pipeline,
            revisionId: props.revision,
            sourceId: props.sourceId,
            requestId: id,
          },
    );
    if (ticket !== epoch) return;
    state.value = "waiting";
    await poll(ticket, id, 1);
  } catch {
    if (ticket === epoch)
      state.value = state.value === "sending" ? "failed" : "invalid";
  }
};
</script>
<template>
  <details
    ref="details"
    :data-decision-entry="isDecision || undefined"
    :open="scenario !== undefined"
  >
    <summary class="cursor-pointer">
      {{
        t(
          isDecision
            ? "decision.entry"
            : scenario !== undefined
              ? "scenario.edit"
              : "pipeline.partition.runNow",
        )
      }}
    </summary>
    <fieldset class="mt-2 grid min-w-0 gap-3" :disabled="busy">
      <legend class="break-all text-xs">
        {{ t("pipeline.partition.deployHelp", { revision }) }}
      </legend>
      <slot />
      <UiInput v-model="groupId" :label="t('pipeline.partition.group')" />
      <UiInput
        v-model="filename"
        :label="
          t(
            isDecision
              ? 'decision.filename'
              : scenario !== undefined
                ? 'scenario.filename'
                : 'pipeline.partition.filename',
          )
        "
        :help="t('pipeline.partition.match', { pattern: pattern || '—' })"
      />
      <UiSelect
        v-if="!replayOnly && !isolated"
        v-model="kind"
        :label="t('pipeline.partition.inputs')"
        :options="options"
      />
      <template v-if="isolated"
        ><p class="break-all text-xs">
          {{ t("pipeline.discovery.run") }} · {{ report?.run }}
        </p></template
      >
      <template v-else-if="kind === 'replay'">
        <p class="break-all text-xs">
          {{ t("pipeline.discovery.run") }} · {{ report?.run }}
        </p>
        <UiSelect
          v-if="action !== 'repeat'"
          v-model="key"
          :label="t('pipeline.partition.target')"
          :options="targets"
        />
        <UiSelect
          v-model="action"
          :label="t('pipeline.partition.action')"
          :options="[
            { value: 'repeat', label: t('pipeline.discovery.repeat') },
            ...(targets.length
              ? [
                  { value: 'split', label: t('pipeline.partition.refine') },
                  { value: 'merge', label: t('pipeline.partition.collapse') },
                  { value: 'keep', label: t('pipeline.partition.retain') },
                ]
              : []),
          ]"
        />
      </template>
      <template v-else>
        <UiInput
          v-for="name in selectors"
          :key="name"
          :label="t('pipeline.partition.input_' + name)"
          :model-value="fields[name] ?? ''"
          @update:model-value="fields[name] = $event ?? ''"
        />
        <UiButton
          variant="secondary"
          :disabled="inputs.length >= 8"
          @click="add"
          >{{ t("pipeline.partition.addInput") }}</UiButton
        >
        <div
          v-for="(source, index) in inputs"
          :key="index"
          class="break-all text-xs"
        >
          {{ JSON.stringify(source) }}
          <UiButton variant="ghost" @click="inputs.splice(index, 1)">{{
            t("pipeline.partition.removeInput")
          }}</UiButton>
        </div>
      </template>
      <UiButton
        variant="secondary"
        :disabled="
          busy ||
          decision === null ||
          scenario === null ||
          (kind !== 'replay' && !inputs.length)
        "
        :action="submit"
        >{{
          t(
            isDecision
              ? "decision.submit"
              : scenario !== undefined
                ? "scenario.run"
                : "pipeline.partition.submit",
          )
        }}</UiButton
      >
    </fieldset>
    <p v-if="state !== 'idle'" role="status" :data-submission="state">
      {{ t("pipeline.partition." + state) }}
    </p>
  </details>
</template>
