<script setup lang="ts">
import {
  ArrowsPointingOutIcon,
  MagnifyingGlassMinusIcon,
  MagnifyingGlassPlusIcon,
} from "@heroicons/vue/24/outline";
import { Background } from "@vue-flow/background";
import { Controls } from "@vue-flow/controls";
import { VueFlow } from "@vue-flow/core";
import type { Connection, Edge, NodeProps } from "@vue-flow/core";
import "@vue-flow/core/dist/style.css";
import "@vue-flow/core/dist/theme-default.css";
import "@vue-flow/controls/dist/style.css";
import type { EditorNode, EditorNodeData } from "../../types/pipeline-editor";
import type {
  PipelineDiagnostic,
  PipelineReference,
} from "../../utils/pipeline";
import { pipelinePalette } from "../../utils/pipeline-visuals";
import type { EditorCanvasHandle } from "./EditorCanvas";
import EditorNodeView from "./EditorNode.vue";
import { usePipelineViewport } from "../../composables/usePipelineViewport";

/** The editor owns the authored graph; VueFlow publishes view changes through these models. */
const nodes = defineModel<EditorNode[]>("nodes", { required: true });
const edges = defineModel<Edge[]>("edges", { required: true });
defineProps<{ issues: readonly PipelineDiagnostic[] }>();
const emit = defineEmits<{
  /** The editor validates each connection before adding it to the graph. */
  connect: [candidate: Connection];
  configure: [nodeId: string];
  remove: [nodeId: string];
  /** Commit the final drag position to the editor's undo history. */
  dragStop: [];
  edgesChange: [];
}>();
const { flow, canvas } = usePipelineViewport();

const fitGraph = () => {
  void flow.fitView({ padding: 0.2, maxZoom: 1 });
};

const revealNode = (nodeId: string, fit = true) => {
  const node = flow.findNode(nodeId);
  if (node) flow.addSelectedNodes([node]);
  if (fit)
    void nextTick(() =>
      flow.fitView({ nodes: [nodeId], padding: 0.7, maxZoom: 1 }),
    );
};

const selectAll = () => {
  flow.addSelectedNodes(flow.getNodes.value);
  flow.addSelectedEdges(flow.getEdges.value);
};

const selection: EditorCanvasHandle["selection"] = () => ({
  nodeIds: new Set(
    flow.getNodes.value.filter((node) => node.selected).map((node) => node.id),
  ),
  edgeIds: new Set(
    flow.getEdges.value.filter((edge) => edge.selected).map((edge) => edge.id),
  ),
});

defineExpose({
  fitGraph,
  revealNode,
  selectAll,
  selection,
} satisfies EditorCanvasHandle);
defineSlots<{
  "linked-preview"(props: { reference: PipelineReference }): unknown;
}>();
</script>
<template>
  <div
    ref="canvas"
    class="relative h-full min-h-[180px] min-w-0 overflow-hidden bg-canvas"
    role="region"
    :aria-label="$t('pipeline.composition.canvas')"
  >
    <VueFlow
      id="pipeline-editor"
      v-model:nodes="nodes"
      v-model:edges="edges"
      :fit-view-on-init="true"
      :default-edge-options="{
        type: 'smoothstep',
        style: {
          stroke: 'var(--ui-border-control)',
          strokeWidth: 1.5,
        },
      }"
      :fit-view-params="{ padding: 0.2, maxZoom: 1 }"
      :min-zoom="0.1"
      :delete-key-code="null"
      @nodes-initialized="fitGraph"
      @connect="emit('connect', $event)"
      @node-click="({ node }) => emit('configure', node.id)"
      @node-drag-stop="emit('dragStop')"
      @edges-change="emit('edgesChange')"
    >
      <Background :gap="24" :size="0.6" />
      <Controls
        :show-zoom="false"
        :show-fit-view="false"
        :show-interactive="false"
      >
        <UiIconButton
          :icon="MagnifyingGlassPlusIcon"
          :label="$t('pipeline.composition.zoom_in')"
          variant="ghost"
          @click="flow.zoomIn()"
        />
        <UiIconButton
          :icon="MagnifyingGlassMinusIcon"
          :label="$t('pipeline.composition.zoom_out')"
          variant="ghost"
          @click="flow.zoomOut()"
        />
        <UiIconButton
          :icon="ArrowsPointingOutIcon"
          :label="$t('pipeline.composition.fit')"
          variant="ghost"
          @click="fitGraph"
        />
      </Controls>
      <template #node-custom="node: NodeProps<EditorNodeData>">
        <EditorNodeView
          :id="node.id"
          :selected="node.selected"
          :data="node.data"
          :issues="issues.filter((issue) => issue.nodeId === node.id)"
          @configure="emit('configure', node.id)"
          @remove="emit('remove', node.id)"
        >
          <template #linked-preview="{ reference }">
            <slot name="linked-preview" :reference="reference" />
          </template>
        </EditorNodeView>
      </template>
    </VueFlow>
    <details
      class="absolute start-3 top-3 max-w-[calc(100%-24px)] border border-layer-border bg-layer p-2 text-ui-meta text-muted"
    >
      <summary class="cursor-pointer">
        {{ $t("pipeline.chrome.legend") }}
      </summary>
      <ul class="mt-2 flex flex-wrap gap-3">
        <li
          v-for="(item, key) in pipelinePalette"
          :key="key"
          class="flex items-center gap-1"
        >
          <span
            class="h-2.5 w-2.5"
            :style="{ backgroundColor: item.color }"
            aria-hidden="true"
          />{{ $t(item.label) }}
        </li>
      </ul>
    </details>
  </div>
</template>
