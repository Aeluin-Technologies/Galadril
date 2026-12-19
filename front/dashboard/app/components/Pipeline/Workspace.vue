<script setup lang="ts">
import { useOnboardingStore } from "~/stores/useOnboarding";
import type { PluginBlock } from "~/utils/plugin-blocks";
import { usePipelineEditor } from "~/composables/usePipelineEditor";
import type {
  AuthoringCommand,
  NodeConfig,
  PipelineArtifact,
  StepKind,
} from "~/utils/pipeline";
import type { EditorCanvasHandle } from "./EditorCanvas";
const { locale, t } = useI18n();
const props = defineProps<{ pipelineId?: string }>();
const { session } = useAccount();
let active = true;
let epoch = 0;
const labels = shallowRef<PluginBlock[]>([]);
const catalog = usePipelineCatalog();
const artifact = shallowRef<PipelineArtifact>();
const loading = ref(!!props.pipelineId);
const busy = ref(false);
const notice = ref("");
const operationError = ref("");
const message = ref("");
const deleting = ref(false);
const view = ref<"edit" | "proposals" | "history">("edit");
const checking = ref(false);
let validationTimer: ReturnType<typeof setTimeout> | undefined;
const branch = ref("main");
const conflicted = ref(false);
const configurationVersion = ref(0);
const identifier = ref(
  props.pipelineId ?? `pipeline-${crypto.randomUUID().slice(0, 8)}`,
);
useHead(() => ({ htmlAttrs: { lang: locale.value } }));
const editor = usePipelineEditor();
const canvas = useTemplateRef<EditorCanvasHandle>("canvas");
const { name, nodes, edges, failure, validated, canUndo, canRedo } = editor;
const savedGraph = ref("");
const draftDefinition = computed(() => editor.draft());
function signature() {
  return JSON.stringify(editor.draft());
}
const dirty = computed(() => savedGraph.value !== signature());
function checkpoint(value: PipelineArtifact, snapshot = signature()) {
  artifact.value = value;
  savedGraph.value = snapshot;
}
async function refresh() {
  if (!props.pipelineId) return;
  const request = ++epoch;
  loading.value = true;
  operationError.value = "";
  try {
    const result = await catalog.read(props.pipelineId);
    const available = await catalog.capabilities().catch(() => []);
    if (request !== epoch) return;
    labels.value = available ?? [];
    editor.load(result, labels.value);
    checkpoint(result);
    const requested = useRoute().query.branch;
    if (typeof requested === "string") switchBranch(requested);
  } catch {
    if (request === epoch)
      operationError.value = t("pipeline.library.loadError");
  } finally {
    if (request === epoch) loading.value = false;
  }
}
async function persist() {
  if (
    busy.value ||
    checking.value ||
    failure.value ||
    editor.diagnostics.value.length ||
    (props.pipelineId && !artifact.value)
  )
    return;
  const request = epoch;
  busy.value = true;
  notice.value = "";
  operationError.value = "";
  try {
    const snapshot = signature();
    const definition = editor.draft();
    const result = await catalog.save(
      identifier.value,
      definition,
      artifact.value?.head_revision_id,
      message.value,
      branch.value,
    );
    if (request !== epoch) return;
    checkpoint(result, snapshot);
    useOnboardingStore().setStepCompleted("pipeline");
    message.value = "";
    notice.value = t("pipeline.library.saved");
    if (!props.pipelineId)
      await navigateTo(`/pipeline/${encodeURIComponent(identifier.value)}`, {
        replace: true,
      });
  } catch (error) {
    if (request !== epoch) return;
    conflicted.value = error instanceof Error && error.message === "CONFLICT";
    operationError.value = t(
      conflicted.value
        ? "pipeline.collaboration.diverged"
        : "pipeline.library.saveError",
    );
  } finally {
    if (request === epoch) busy.value = false;
  }
}
async function transition(command: AuthoringCommand) {
  if (!artifact.value || busy.value || dirty.value) return;
  const request = epoch;
  busy.value = true;
  operationError.value = "";
  notice.value = "";
  try {
    let current = artifact.value;
    if (command.operation === "publish" && current.lifecycle !== "approved") {
      current = await catalog.author(
        identifier.value,
        current.definition,
        { operation: "approve" },
        current.head_revision_id,
      );
      if (request !== epoch) return;
      checkpoint(current, savedGraph.value);
    }
    const result = await catalog.author(
      identifier.value,
      current.definition,
      command,
      current.head_revision_id,
    );
    if (request !== epoch) return;
    checkpoint(result, savedGraph.value);
    notice.value = t(`pipeline.lifecycle.done.${command.operation}`);
  } catch (error) {
    if (request === epoch)
      operationError.value = t(
        error instanceof Error && error.message === "CONFLICT"
          ? "pipeline.collaboration.diverged"
          : "pipeline.lifecycle.failed",
      );
  } finally {
    if (request === epoch) busy.value = false;
  }
}
function switchBranch(value: string | undefined) {
  if (!value) return;
  if (!artifact.value || dirty.value || busy.value) return;
  const definition =
    value === "main"
      ? artifact.value.definition
      : artifact.value.authoring?.branches[value]?.definition;
  if (!definition) return;
  branch.value = value;
  editor.load(
    { ...artifact.value, name: definition.name, definition },
    labels.value,
  );
  savedGraph.value = signature();
  configuring.value = false;
  view.value = "edit";
  void navigateTo(
    { query: { ...useRoute().query, branch: value } },
    { replace: true },
  );
}
function changedWorkspace(value: PipelineArtifact) {
  artifact.value = value;
  const definition =
    branch.value === "main"
      ? value.definition
      : value.authoring?.branches[branch.value]?.definition;
  if (!definition) return;
  editor.load({ ...value, name: definition.name, definition }, labels.value);
  savedGraph.value = signature();
  notice.value = "";
}
function rebased(
  value: PipelineArtifact,
  definition: import("~/utils/pipeline").Definition,
) {
  changedWorkspace(value);
  editor.load({ ...value, definition, name: definition.name }, labels.value);
  conflicted.value = false;
  operationError.value = "";
}
async function retire() {
  if (!artifact.value || busy.value) return;
  const request = epoch;
  busy.value = true;
  operationError.value = "";
  try {
    await catalog.remove(identifier.value, artifact.value.head_revision_id);
    if (request !== epoch) return;
    deleting.value = false;
    await navigateTo("/pipeline");
  } catch {
    if (request === epoch)
      operationError.value = t("pipeline.library.deleteError");
  } finally {
    if (request === epoch) busy.value = false;
  }
}
onMounted(() => {
  void refresh();
});
function clear() {
  epoch++;
  labels.value = [];
  catalog.cancel();
  artifact.value = undefined;
  branch.value = "main";
  conflicted.value = false;
  clearTimeout(validationTimer);
  editor.clear();
  opener = null;
  configuring.value = false;
  selected.value = undefined;
  notice.value = "";
  operationError.value = "";
  savedGraph.value = "";
  busy.value = false;
  loading.value = false;
}
onDeactivated(() => {
  active = false;
  clear();
});
onActivated(() => {
  active = true;
  if (props.pipelineId && !artifact.value && !loading.value) void refresh();
});
watch([() => session.value?.tenant, () => session.value?.subject], () => {
  clear();
  if (active) void refresh();
});
onMounted(() => window.addEventListener("pengolo-access-invalidated", clear));
onBeforeUnmount(() =>
  window.removeEventListener("pengolo-access-invalidated", clear),
);
const pluginsOpen = ref(false);
const pickingModel = ref(false);
function pluginSelected(plugin: PluginBlock) {
  try {
    editor.addPlugin(plugin);
    labels.value = [
      ...labels.value.filter(
        (item) =>
          item.id !== plugin.id || item.pluginVersion !== plugin.pluginVersion,
      ),
      plugin,
    ];
  } catch {
    failure.value = true;
  }
}
const linking = ref(false),
  configuring = ref(false),
  selected = ref<string>();
let opener: HTMLElement | null = null;
watch(
  configuring,
  (open) => {
    if (open) return;
    const previous = opener;
    opener = null;
    if (active && previous?.isConnected)
      previous.focus({ preventScroll: true });
  },
  { flush: "post" },
);
const current = computed(() =>
  nodes.value.find((node) => node.id === selected.value),
);
const incoming = computed(() =>
  edges.value.find((edge) => edge.target === selected.value),
);
function add(kind: StepKind | "plugin") {
  if (kind === "plugin" || kind === "inference") {
    pickingModel.value = kind === "inference";
    pluginsOpen.value = true;
    return;
  }
  if (kind === "pipeline") {
    linking.value = true;
    return;
  }
  try {
    editor.add(kind);
  } catch {
    failure.value = true;
  }
}
function linked(artifact: PipelineArtifact, inputSource: string) {
  try {
    if (artifact.pipeline_id === identifier.value)
      throw new Error("PIPELINE_CYCLE");
    editor.add("pipeline", artifact, inputSource);
  } catch {
    failure.value = true;
  }
}
const configure = (id: string, fit = true) => {
  if (!configuring.value)
    opener =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
  view.value = "edit";
  canvas.value?.revealNode(id, fit);
  configurationVersion.value++;
  failure.value = false;
  selected.value = id;
  configuring.value = true;
};
function save(config: NodeConfig, upstream: string, branch: string) {
  if (!selected.value) return;
  try {
    editor.configure(selected.value, config, upstream, branch);
  } catch {
    failure.value = true;
  }
}
const addPartition = () => {
  const id = editor.add("inference", undefined, undefined, undefined, true);
  configure(id, false);
};
const bind = async (ontology: string) => {
  if (
    !artifact.value ||
    !current.value ||
    dirty.value ||
    busy.value ||
    branch.value !== "main"
  )
    return;
  const request = epoch;
  busy.value = true;
  operationError.value = "";
  notice.value = "";
  try {
    const revision = await catalog.bind(
      identifier.value,
      current.value.id,
      ontology,
      artifact.value.head_revision_id,
    );
    if (request !== epoch) return;
    const result = await catalog.read(identifier.value);
    if (request !== epoch) return;
    if (
      result.pipeline_id !== identifier.value ||
      result.head_revision_id !== revision ||
      dirty.value
    )
      throw new Error("CONFLICT");
    configuring.value = false;
    changedWorkspace(result);
    notice.value = t("pipeline.partition.bound");
  } catch (error) {
    if (request !== epoch) return;
    conflicted.value = error instanceof Error && error.message === "CONFLICT";
    operationError.value = t(
      conflicted.value
        ? "pipeline.collaboration.diverged"
        : "pipeline.partition.failed",
    );
  } finally {
    if (request === epoch) busy.value = false;
  }
};
const keyboard = (event: KeyboardEvent) => {
  if (
    event.target instanceof HTMLElement &&
    event.target.closest(
      "input, select, textarea, [contenteditable=true], [role=combobox], [data-ui=pipeline-inspector]",
    )
  )
    return;
  const modifier = event.ctrlKey || event.metaKey;
  const key = event.key.toLowerCase();
  if (modifier && (key === "z" || key === "y")) {
    event.preventDefault();
    if (key === "y" || event.shiftKey) editor.redo();
    else editor.undo();
  } else if (modifier && key === "a") {
    event.preventDefault();
    canvas.value?.selectAll();
  } else if (event.key === "Delete" || event.key === "Backspace") {
    event.preventDefault();
    const selection = canvas.value?.selection();
    if (!selection || (!selection.nodeIds.size && !selection.edgeIds.size))
      return;

    const { nodeIds, edgeIds } = selection;
    nodes.value = nodes.value.filter((node) => !nodeIds.has(node.id));
    edges.value = edges.value.filter(
      (edge) =>
        !nodeIds.has(edge.source) &&
        !nodeIds.has(edge.target) &&
        !edgeIds.has(edge.id),
    );
    editor.remember();
  }
};
const arrange = () => {
  try {
    editor.arrange();
    void nextTick(() => canvas.value?.fitGraph());
  } catch {
    failure.value = true;
  }
};
async function validate() {
  if (!active || loading.value || checking.value) return;
  const checkedSignature = signature();
  checking.value = true;
  try {
    await editor.validate();
  } catch {
    /* Diagnostics own validation failures. */
  } finally {
    checking.value = false;
    if (active && checkedSignature !== signature()) {
      clearTimeout(validationTimer);
      validationTimer = setTimeout(() => {
        void validate();
      }, 1200);
    }
  }
}
watch(
  [signature, nodes, edges],
  () => {
    clearTimeout(validationTimer);
    validationTimer = setTimeout(() => {
      void validate();
    }, 1200);
  },
  { immediate: true },
);
onBeforeUnmount(() => clearTimeout(validationTimer));
</script>
<template>
  <section
    class="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-canvas"
    :aria-label="$t('pipeline.composition.editor')"
    @keydown="keyboard"
  >
    <PipelineCommandBar
      v-model="name"
      v-model:view="view"
      :artifact="artifact"
      :branch="branch"
      :dirty="dirty"
      :busy="busy"
      :loading="loading"
      :can-save="
        validated && !checking && !failure && !editor.diagnostics.value.length
      "
      :can-approve="validated && !checking && !editor.diagnostics.value.length"
      @save="persist"
      @branch="switchBranch"
      @transition="(operation) => transition({ operation })"
      @remove="deleting = true"
      @failure="failure = true"
    />
    <p v-if="loading" role="status">{{ $t("pipeline.library.loading") }}</p>
    <p
      v-if="notice && !operationError && !dirty"
      role="status"
      class="px-5 text-sm text-success"
    >
      {{ notice }}
    </p>
    <p v-if="operationError" role="alert" class="px-5 text-sm text-danger">
      {{ operationError }}
    </p>
    <UiButton
      v-if="operationError && !artifact"
      variant="secondary"
      :disabled="loading"
      @click="refresh"
      >{{ $t("pipeline.library.retry") }}</UiButton
    >
    <PipelineRebase
      v-if="conflicted && artifact"
      :artifact="artifact"
      :definition="draftDefinition"
      :branch="branch"
      @apply="rebased"
    />
    <section
      v-if="view !== 'edit'"
      :id="`pipeline-panel-${view}`"
      role="tabpanel"
      :aria-labelledby="`pipeline-tab-${view}`"
      class="min-h-0 min-w-0 flex-1 overflow-auto p-4 sm:p-6"
    >
      <PipelineCollaboration
        v-if="artifact"
        :artifact="artifact"
        :branch="branch"
        :disabled="busy || dirty"
        :mode="view"
        @changed="changedWorkspace"
        @checkout="switchBranch"
      /><UiEmptyState
        v-else
        :title="$t('pipeline.chrome.saveForHistory')"
        :description="$t('pipeline.chrome.saveForHistoryHelp')"
      />
    </section>
    <UiDialog
      :open="deleting"
      :title="$t('pipeline.library.delete')"
      @close="deleting = false"
      ><p>{{ $t("pipeline.library.deleteHelp") }}</p>
      <template #footer
        ><UiButton variant="secondary" @click="deleting = false">{{
          $t("pipeline.library.cancel")
        }}</UiButton
        ><UiButton variant="danger" :loading="busy" @click="retire">{{
          $t("pipeline.library.delete")
        }}</UiButton></template
      ></UiDialog
    >
    <div
      v-show="view === 'edit'"
      v-if="!loading && (!props.pipelineId || artifact)"
      id="pipeline-panel-edit"
      :inert="busy"
      role="tabpanel"
      aria-labelledby="pipeline-tab-edit"
      class="flex min-h-0 min-w-0 flex-1 flex-col"
    >
      <PipelineToolbar
        :blocks="nodes.length"
        :transfers="
          nodes.filter((node) => node.data.stepType === 'pipeline').length
        "
        :can-undo="canUndo"
        :can-redo="canRedo"
        :checking="checking"
        :validated="validated"
        :failed="failure"
        :issues="editor.diagnostics.value.length"
        @add="add"
        @undo="editor.undo"
        @redo="editor.redo"
        @arrange="arrange"
        @failure="failure = true"
      />
      <details
        v-if="editor.diagnostics.value.length || failure"
        class="shrink-0 border-b border-border bg-surface px-4 text-xs"
      >
        <summary class="cursor-pointer py-1 text-muted">
          {{
            $t(
              failure
                ? "pipeline.chrome.checkUnavailable"
                : "pipeline.chrome.issues",
              { count: editor.diagnostics.value.length },
            )
          }}
        </summary>
        <p
          v-if="failure && !editor.diagnostics.value.length"
          class="py-2 text-danger"
        >
          {{ $t("pipeline.chrome.checkUnavailable") }}
        </p>
        <UiButton
          v-if="failure"
          variant="ghost"
          size="sm"
          :disabled="checking"
          @click="validate"
          >{{ $t("pipeline.library.retry") }}</UiButton
        >
        <PipelineDiagnostics
          :issues="editor.diagnostics.value"
          :nodes="nodes"
          :edges="edges"
          @select="configure"
          @repair="
            (repaired) => {
              edges = repaired;
              editor.remember();
            }
          "
        />
      </details>
      <div
        class="grid min-h-0 min-w-0 flex-1 overflow-hidden border-b border-layer-border"
        :class="
          configuring && current
            ? 'grid-rows-[minmax(11.25rem,2fr)_minmax(0,3fr)] lg:grid-cols-[minmax(0,1fr)_23rem] lg:grid-rows-[minmax(0,1fr)]'
            : ''
        "
      >
        <PipelineEditorCanvas
          ref="canvas"
          v-model:nodes="nodes"
          v-model:edges="edges"
          :issues="editor.diagnostics.value"
          @connect="editor.connect"
          @configure="configure($event, false)"
          @remove="editor.remove"
          @drag-stop="editor.remember"
          @edges-change="validated = false"
        >
          <template #linked-preview="{ reference }">
            <PipelineLinkedPreview :reference="reference" />
          </template>
        </PipelineEditorCanvas>
        <PipelineBlockSettings
          v-if="configuring && current"
          :key="`${current.id}:${configurationVersion}`"
          v-model="configuring"
          :issues="
            editor.diagnostics.value.filter(
              (issue) => issue.nodeId === current?.id,
            )
          "
          :pipeline="identifier"
          :revision="artifact?.published_revision_id"
          :can-bind="!!artifact && !dirty && !busy && branch === 'main'"
          :node="current"
          :catalog="labels"
          :failed="failure"
          :nodes="nodes"
          :edges="edges"
          :incoming="incoming?.source ?? ''"
          :branch="incoming?.sourceHandle ?? ''"
          @bind="bind"
          @save="save"
        />
      </div>
      <PipelinePluginPicker
        v-model="pluginsOpen"
        :computation="pickingModel"
        @partition="addPartition"
        @select="pluginSelected"
      />
      <PipelineLinkPicker
        v-model="linking"
        :pipeline-id="identifier"
        @select="linked"
      />
    </div>
  </section>
</template>
