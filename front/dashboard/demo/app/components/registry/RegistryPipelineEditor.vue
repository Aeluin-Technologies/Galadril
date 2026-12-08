<script setup lang="ts">
import type { Connection, Edge } from "@vue-flow/core";
import EditorCanvas from "../../../../app/components/Pipeline/EditorCanvas.vue";
import type { EditorNode } from "../../../../app/types/pipeline-editor";
import {
  graphFromDefinition,
  validateConnections,
} from "../../../../app/utils/pipeline";
import type { Definition } from "../../../../app/utils/pipeline";

const props = defineProps<{ definition: Definition }>();
const authored = graphFromDefinition(props.definition);
const nodes = shallowRef<EditorNode[]>(authored.nodes);
const edges = shallowRef<Edge[]>(authored.edges);
const focusedNode = ref("");
const note = ref("");
const selected = computed(() =>
  nodes.value.find((node) => node.id === focusedNode.value),
);

const connect = (connection: Connection) => {
  const edge: Edge = {
    ...connection,
    id: `${connection.source}:${connection.target}`,
  };
  if (edges.value.some(({ id }) => id === edge.id)) return;

  try {
    validateConnections(nodes.value, [...edges.value, edge]);
  } catch {
    note.value = "That connection would make the local graph invalid.";
    return;
  }
  edges.value = [...edges.value, edge];
  note.value = "Connection added to the demo draft.";
};

const remove = (nodeId: string) => {
  nodes.value = nodes.value.filter(({ id }) => id !== nodeId);
  edges.value = edges.value.filter(
    ({ source, target }) => source !== nodeId && target !== nodeId,
  );
  focusedNode.value = "";
  note.value = "Block removed from the demo draft.";
};
</script>

<template>
  <section class="space-y-4" aria-label="Local pipeline draft">
    <p class="text-ui text-muted">
      Move or connect blocks in the local draft. Select a block to inspect its
      configuration.
    </p>
    <div class="h-[32rem] min-w-0 border border-layer-border">
      <EditorCanvas
        v-model:nodes="nodes"
        v-model:edges="edges"
        :issues="[]"
        @connect="connect"
        @configure="focusedNode = $event"
        @remove="remove"
      />
    </div>
    <section
      v-if="selected"
      class="bg-layer p-4"
      aria-label="Selected pipeline block"
    >
      <h3 class="text-ui font-semibold">
        {{ selected.data.title ?? selected.id }}
      </h3>
      <p class="mt-1 text-ui text-muted">{{ selected.data.stepType }}</p>
      <pre class="mt-3 overflow-auto font-mono text-ui-meta">{{
        JSON.stringify(selected.data.config, null, 2)
      }}</pre>
    </section>
    <p v-if="note" role="status" class="text-ui">{{ note }}</p>
  </section>
</template>
