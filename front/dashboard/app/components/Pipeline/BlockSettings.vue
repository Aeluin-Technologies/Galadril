<script setup lang="ts">
import { XMarkIcon } from "@heroicons/vue/24/outline";
import {
  branchLabels,
  canInvestigate,
  copyConfig,
  isScheduled,
  partitionEventTarget,
} from "~/utils/pipeline";
import type { NodeConfig, GraphEdge } from "~/utils/pipeline";
import type { EditorNode } from "~/types/pipeline-editor";
const props = defineProps<{
  pipeline: string;
  canBind: boolean;
  revision?: string | null;
  node: EditorNode;
  catalog: readonly import("~/utils/plugin-blocks").PluginBlock[];
  nodes: EditorNode[];
  edges: GraphEdge[];
  incoming: string;
  branch: string;
  failed?: boolean;
  issues?: readonly import("~/utils/pipeline").PipelineDiagnostic[];
}>();
const open = defineModel<boolean>({ required: true });
const title = ref<HTMLHeadingElement | null>(null);
const formId = useId();
onMounted(() => title.value?.focus({ preventScroll: true }));
const dismiss = (event: KeyboardEvent) => {
  if (event.defaultPrevented) return;
  event.preventDefault();
  event.stopPropagation();
  open.value = false;
};
const emit = defineEmits<{
  bind: [ontology: string];
  save: [config: NodeConfig, upstream: string, branch: string];
}>();
const draft = ref<NodeConfig>(copyConfig(props.node.data.config));
const upstream = ref(props.incoming),
  label = ref(props.branch);
const ontology = ref("");
const unchanged = computed(
  () =>
    JSON.stringify(draft.value) === JSON.stringify(props.node.data.config) &&
    upstream.value === props.incoming &&
    label.value === props.branch,
);
const advanced = ref(false);
const available = ref(!props.node.data.config.capability_id);
const parent = computed(() =>
  props.nodes.find((node) => node.id === upstream.value),
);
const children = computed(() => {
  const targets = new Set(
    props.edges
      .filter((edge) => edge.source === props.node.id)
      .map((edge) => edge.target),
  );
  return props.nodes.filter((node) => targets.has(node.id));
});
const reportTarget = computed(() =>
  partitionEventTarget(parent.value, props.node),
);
const reportFields = {
  gol_event_symbol_key: "eventType",
  gol_symbol_key: "entityType",
  gol_transfer_symbol_key: "transfer",
};
watch(
  reportTarget,
  (target) => {
    if (!target) return;
    const params = { ...draft.value.params };
    for (const key of Object.keys(reportFields)) {
      if (!params[key]) params[key] = target;
    }
    draft.value = { ...draft.value, params };
  },
  { immediate: true },
);
const choices = computed(() =>
  props.nodes
    .filter(
      (node) => node.id !== props.node.id && node.data.stepType !== "pipeline",
    )
    .map((node) => ({ value: node.id, label: node.data.title ?? node.id })),
);
const sourceCapabilities = computed(() =>
  props.catalog.filter((item) =>
    props.nodes.some(
      (entry) =>
        entry.data.stepType === "source" &&
        entry.data.config.capability_id === item.id &&
        entry.data.config.capability_version === item.pluginVersion,
    ),
  ),
);
const strategy = computed({
  get: () => (draft.value.routing === "conditions" ? "conditions" : "advanced"),
  set: (value: string) => {
    if (value === "conditions")
      draft.value = {
        ...draft.value,
        routing: "conditions",
        params: {
          conditions: [],
          match_branch: "match",
          default_branch: "other",
        },
        branch_labels: ["match", "other"],
      };
    else
      draft.value = {
        ...draft.value,
        routing: "regex",
        params: {
          field: "record.raw_payload.content",
          pattern: "",
          match_branch: "match",
          default_branch: "other",
        },
      };
  },
});
watch(upstream, () => {
  label.value =
    parent.value?.data.stepType === "route"
      ? (branchLabels(parent.value.data.config)[0] ?? "")
      : "";
});
</script>
<template>
  <aside
    v-if="open"
    data-ui="pipeline-inspector"
    role="region"
    :aria-label="$t('pipeline.composition.configure')"
    class="cds--layer-two flex min-h-0 min-w-0 flex-col overflow-hidden border-t border-layer-border bg-layer lg:border-s lg:border-t-0"
    @keydown.esc="dismiss"
  >
    <header
      class="flex shrink-0 items-start justify-between gap-2 border-b border-layer-border bg-layer px-4 py-3"
    >
      <div class="min-w-0">
        <h2
          ref="title"
          tabindex="-1"
          class="ui-heading-section focus:outline-none"
        >
          {{ $t("pipeline.inspector.title") }}
        </h2>
        <p class="break-all text-xs text-muted">
          {{ node.data.title ?? node.id }}
        </p>
      </div>
      <UiIconButton
        :icon="XMarkIcon"
        :label="$t('ui.actions.close')"
        variant="ghost"
        @click="open = false"
      />
    </header>
    <form
      :id="formId"
      class="min-h-0 flex-1 space-y-4 overflow-y-auto p-4"
      @submit.prevent="
        emit('save', draft, isScheduled(draft) ? '' : upstream, label)
      "
    >
      <UiAlert v-for="(issue, index) in issues ?? []" :key="index" tone="danger"
        ><p>{{ $t(`pipeline.diagnostics.codes.${issue.code}`) }}</p>
        <p class="mt-1 text-xs">
          {{ $t(`pipeline.diagnostics.help.${issue.code}`) }}
        </p></UiAlert
      >
      <UiAlert v-if="failed" tone="danger">{{
        $t("pipeline.composition.invalid")
      }}</UiAlert>
      <UiSelect
        v-if="node.data.stepType !== 'source' && !isScheduled(draft)"
        v-model="upstream"
        :label="$t('pipeline.composition.incoming')"
        :options="[
          { value: '', label: $t('pipeline.composition.unconnected') },
          ...choices,
        ]"
      />
      <UiSelect
        v-if="!isScheduled(draft) && parent?.data.stepType === 'route'"
        v-model="label"
        :label="$t('pipeline.composition.branch')"
        :options="
          branchLabels(parent.data.config).map((value) => ({
            value,
            label: value,
          }))
        "
      />
      <p v-if="reportTarget" class="break-all text-sm text-muted">
        {{ $t("pipeline.partition.eventTarget", { symbol: reportTarget }) }}
      </p>
      <PipelinePluginSettings
        v-if="node.data.config.capability_id"
        v-model="draft"
        @available="available = $event"
      />
      <template v-else-if="node.data.stepType === 'route'">
        <UiSelect
          v-model="strategy"
          :label="$t('pipeline.conditions.method')"
          :options="[
            { value: 'conditions', label: $t('pipeline.conditions.business') },
            { value: 'advanced', label: $t('pipeline.conditions.advanced') },
          ]"
        />
        <PipelineConditionsForm
          v-if="strategy === 'conditions'"
          v-model="draft"
          :sources="sourceCapabilities"
          mode="route"
        />
        <PipelineRoutingForm v-else v-model="draft" />
      </template>
      <PipelineConditionsForm
        v-else-if="node.data.stepType === 'filter'"
        v-model="draft"
        :sources="sourceCapabilities"
        mode="filter"
      />
      <p
        v-else-if="node.data.stepType === 'forward'"
        class="text-sm text-muted"
      >
        {{ $t("pipeline.inspector.unionHelp") }}
      </p>
      <p
        v-else-if="node.data.stepType === 'pipeline'"
        class="break-all text-sm text-muted"
      >
        {{ draft.pipeline_ref?.pipeline_id }} ·
        {{ draft.pipeline_ref?.revision_id }}
      </p>
      <PipelinePartitionSettings
        v-else-if="
          node.data.stepType === 'inference' && draft.params?.partition
        "
        v-model="draft"
        :can-investigate="
          canInvestigate(draft.params?.gol_transfer_symbol_key, children)
        "
        :pipeline="pipeline"
        :revision="revision"
        :source-id="parent?.id"
        :pattern="parent?.data.config.match_pattern"
        :group="parent?.data.config.group_id"
        :step="node.id"
      />
      <template v-else-if="reportTarget">
        <UiInput
          v-for="(field, key) in reportFields"
          :key="key"
          required
          :label="$t('pipeline.partition.' + field)"
          :model-value="String(draft.params?.[key] ?? '')"
          @update:model-value="
            draft.params = { ...draft.params, [key]: $event ?? '' }
          "
        />
      </template>
      <PipelineNativeSettings
        v-else
        v-model="draft"
        :kind="node.data.stepType"
      />
      <details
        v-if="
          !['source', 'filter', 'forward', 'pipeline'].includes(
            node.data.stepType,
          )
        "
      >
        <summary class="cursor-pointer text-sm">
          {{ $t("pipeline.partition.bind") }}
        </summary>
        <div class="grid gap-2 pt-2">
          <UiInput
            v-model="ontology"
            :label="$t('pipeline.partition.ontology')"
            :help="$t('pipeline.partition.bindHelp')"
          />
          <UiButton
            variant="secondary"
            :disabled="!canBind || !unchanged || !ontology.trim()"
            @click="emit('bind', ontology.trim())"
            >{{ $t("pipeline.partition.bind") }}</UiButton
          >
        </div>
      </details>
      <details>
        <summary class="cursor-pointer text-sm text-muted">
          {{ $t("pipeline.plugins.advanced") }}
        </summary>
        <div class="mt-3 space-y-3">
          <UiCheckbox
            v-model="advanced"
            :label="$t('pipeline.inspector.showConfig')"
          />
          <pre
            v-if="advanced"
            class="max-h-64 overflow-auto whitespace-pre-wrap break-all text-xs"
            >{{ JSON.stringify(draft, null, 2) }}</pre>
        </div>
      </details>
    </form>
    <footer class="shrink-0 border-t border-layer-border bg-layer p-4">
      <UiButton
        :disabled="!available"
        type="submit"
        :form="formId"
        class="w-full"
      >
        {{ $t("pipeline.composition.apply") }}
      </UiButton>
    </footer>
  </aside>
</template>
