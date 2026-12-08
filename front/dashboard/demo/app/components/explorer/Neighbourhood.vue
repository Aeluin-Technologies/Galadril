<script setup lang="ts">
import { adjacent, byId, objectLabels, relations } from "./knowledge";
import type { KnowledgeObject } from "./knowledge";

const props = defineProps<{ object: KnowledgeObject }>();
const emit = defineEmits<{ select: [id: string] }>();
const expanded = ref<string[]>([]);
const relation = ref("");
const arrowId = useId();
const relationshipOptions = [
  { value: "", label: "All relationships" },
  { value: "Distributes", label: "Distributes" },
  { value: "Supplies", label: "Supplies" },
];
watch(
  () => props.object.id,
  () => {
    expanded.value = [];
  },
);

const graph = computed(() => {
  const centre = props.object;
  const neighboursOf = (id: string) =>
    adjacent(id).filter(
      ({ edge }) => !relation.value || edge.label === relation.value,
    );
  const neighbours = neighboursOf(centre.id).map((link) => link.object);
  const known = new Set([centre.id, ...neighbours.map((object) => object.id)]);
  const extensions = expanded.value
    .filter((id) => known.has(id))
    .flatMap((id) =>
      neighboursOf(id).flatMap(({ object }) => {
        if (known.has(object.id)) return [];
        known.add(object.id);
        return [object];
      }),
    );
  const columns = [[centre], neighbours, extensions];
  const width = extensions.length ? 840 : 560;
  const height = Math.max(
    240,
    Math.max(neighbours.length, extensions.length) * 90,
  );
  const nodes = columns.flatMap((column, index) =>
    column.map((object, row) => ({
      object,
      x: 140 + 280 * index,
      y: (height / (column.length + 1)) * (row + 1),
    })),
  );
  const coordinates = new Map(nodes.map((node) => [node.object.id, node]));
  const edges = relations.flatMap((edge) => {
    if (relation.value && edge.label !== relation.value) return [];
    const from = coordinates.get(edge.from);
    const to = coordinates.get(edge.to);
    if (!from || !to) return [];
    const direction = Math.sign(to.x - from.x);
    return [
      {
        edge,
        from: { ...from, x: from.x + 98 * direction },
        to: { ...to, x: to.x - 100 * direction },
      },
    ];
  });
  return { nodes, edges, width, height, neighbours };
});

const expand = (id: string) => {
  expanded.value = expanded.value.includes(id)
    ? expanded.value.filter((previous) => previous !== id)
    : [...expanded.value, id];
};
</script>

<template>
  <section class="min-w-0 bg-surface" aria-labelledby="graph-heading">
    <div
      class="flex flex-wrap items-end justify-between gap-4 border-b border-border p-4"
    >
      <div>
        <h2 id="graph-heading" class="ui-heading-section">
          Relationship graph
        </h2>
        <p class="mt-1 text-ui text-muted">
          Open a node to focus its neighbourhood. Expand a related object to
          reveal further connections.
        </p>
      </div>
      <UiSelect
        v-model="relation"
        label="Relationship type"
        :options="relationshipOptions"
        class="min-w-52"
      />
    </div>
    <div
      v-if="graph.neighbours.length"
      class="grid min-w-0 xl:grid-cols-[minmax(0,1fr)_16rem]"
    >
      <div
        class="overflow-x-auto border-b border-border bg-surface-muted"
        role="region"
        aria-label="Scrollable relationship graph"
        tabindex="0"
      >
        <div
          class="relative mx-auto"
          :style="{ width: graph.width + 'px', height: graph.height + 'px' }"
        >
          <svg
            aria-hidden="true"
            class="absolute inset-0 text-muted"
            :viewBox="`0 0 ${graph.width} ${graph.height}`"
          >
            <defs>
              <marker
                :id="arrowId"
                viewBox="0 0 8 8"
                refX="7"
                refY="4"
                markerWidth="7"
                markerHeight="7"
                orient="auto-start-reverse"
              >
                <path d="M 0 0 L 8 4 L 0 8 z" fill="currentColor" />
              </marker>
            </defs>
            <line
              v-for="{ edge, from, to } in graph.edges"
              :key="`${edge.from}-${edge.to}`"
              :x1="from.x"
              :y1="from.y"
              :x2="to.x"
              :y2="to.y"
              stroke="currentColor"
              :marker-end="`url(#${arrowId})`"
              vector-effect="non-scaling-stroke"
            />
          </svg>
          <div
            v-for="{ object: node, x, y } in graph.nodes"
            :key="node.id"
            class="absolute w-48 -translate-x-1/2 -translate-y-1/2"
            :style="{ left: x + 'px', top: y + 'px' }"
          >
            <span
              v-if="node.id === object.id"
              class="explorer-graph-node explorer-graph-anchor"
            >
              {{ node.name }}
              <span class="sr-only"> (current object)</span>
            </span>
            <button
              v-else
              type="button"
              class="explorer-graph-node"
              @click="emit('select', node.id)"
            >
              {{ node.name }}
              <span class="sr-only"> ({{ objectLabels[node.type] }})</span>
            </button>
          </div>
        </div>
      </div>
      <div
        class="grid gap-4 p-4 lg:grid-cols-2 xl:grid-cols-1 xl:border-s xl:border-border"
      >
        <div>
          <h3 class="font-semibold">Expand neighbours</h3>
          <ul class="mt-2 flex flex-wrap gap-2">
            <li v-for="node in graph.neighbours" :key="node.id">
              <UiButton
                size="sm"
                variant="secondary"
                :aria-pressed="expanded.includes(node.id)"
                @click="expand(node.id)"
              >
                {{ node.name }}
              </UiButton>
            </li>
          </ul>
        </div>
        <div>
          <h3 class="font-semibold">Visible relationships</h3>
          <ul
            class="mt-2 max-h-56 space-y-1 overflow-y-auto pe-1 text-ui"
            tabindex="0"
            aria-label="Visible relationships"
          >
            <li
              v-for="{ edge } in graph.edges"
              :key="`${edge.from}-${edge.to}`"
            >
              {{ byId.get(edge.from)?.name }}
              <span class="font-medium">{{ edge.label.toLowerCase() }}</span>
              {{ byId.get(edge.to)?.name }}
            </li>
          </ul>
        </div>
      </div>
    </div>
    <UiEmptyState
      v-else
      title="No matching relationships"
      description="Choose another relationship type or open a different object."
    />
  </section>
</template>

<style scoped>
.explorer-graph-node {
  display: grid;
  min-block-size: 2.5rem;
  inline-size: 100%;
  place-content: center;
  padding: 0.25rem 0.5rem;
  border: 1px solid var(--ui-border-control);
  background: var(--ui-surface);
  color: var(--ui-primary-foreground);
  font-size: 0.875rem;
  text-align: center;
}

.explorer-graph-anchor,
button.explorer-graph-node:hover {
  background: var(--ui-primary-subtle);
  border-color: var(--ui-primary-foreground);
}

button.explorer-graph-node:focus-visible {
  outline: 2px solid var(--ui-focus);
  outline-offset: 2px;
}
</style>
