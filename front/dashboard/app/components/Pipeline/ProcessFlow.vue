<script setup lang="ts">
import { flowGraph } from "~/utils/boards/process";
import type { ResultRow } from "~/utils/result-tables";

const props = defineProps<{
  rows: readonly ResultRow[];
  parallel: boolean;
  hypothesis?: boolean;
}>();
const active = defineModel<number | null>({ required: true });
const { t } = useI18n();
const marker = "flow-" + useId().replace(/[^a-zA-Z0-9_-]/g, "");
const graph = computed(() => {
  try {
    return flowGraph(props.rows);
  } catch {
    return null;
  }
});
const select = (index: number) => {
  active.value = active.value === index ? null : index;
};
const caption = (from: string, to: string) =>
  from + (props.parallel ? " ↔ " : " → ") + to;
</script>
<template>
  <div data-process-flow class="grid min-w-0 gap-2">
    <UiAlert v-if="!graph" tone="danger">{{ t("analytics.invalid") }}</UiAlert>
    <template v-else>
      <p class="text-sm text-muted">
        {{
          t(
            hypothesis
              ? "study.hypotheses"
              : parallel
                ? "process.concurrent"
                : "process.frequency",
          )
        }}
      </p>
      <div
        v-if="graph.nodes.length <= 24 && graph.edges.length <= 72"
        class="overflow-x-auto"
      >
        <svg
          viewBox="0 0 640 520"
          class="mx-auto w-full min-w-[32rem] max-w-2xl"
          aria-hidden="true"
        >
          <defs>
            <marker
              :id="marker"
              markerUnits="userSpaceOnUse"
              markerWidth="12"
              markerHeight="12"
              refX="10"
              refY="6"
              orient="auto"
            >
              <path d="M0 0L12 6L0 12Z" class="fill-current" />
            </marker>
          </defs>
          <g
            v-for="(edge, index) in graph.edges"
            :key="index"
            class="cursor-pointer"
            :class="active === index ? 'text-primary-foreground' : 'text-muted'"
            @click="select(index)"
          >
            <title>
              {{ caption(edge.source, edge.target) }}<template
              v-if="!hypothesis"> · {{ edge.count }}</template>
            </title>
            <path
              :d="edge.path"
              fill="none"
              class="stroke-current"
              :stroke-width="1 + Math.min(7, Math.log2(edge.count))"
              :stroke-opacity="active === null || active === index ? 1 : 0.22"
              :marker-end="parallel ? undefined : 'url(#' + marker + ')'"
            />
            <path
              :d="edge.path"
              fill="none"
              class="stroke-current"
              stroke-width="14"
              stroke-opacity="0"
            />
          </g>
          <g v-for="node in graph.nodes" :key="node.name">
            <title>{{ node.name }}</title>
            <circle :cx="node.x" :cy="node.y" r="11" class="fill-current" />
            <text
              :x="node.x"
              :y="node.y + (node.y > 260 ? 30 : -18)"
              text-anchor="middle"
              class="fill-current text-sm"
            >
              {{
                node.name.length > 18 ? node.name.slice(0, 16) + "…" : node.name
              }}
            </text>
          </g>
        </svg>
      </div>
      <p v-else role="status">{{ t("process.dense") }}</p>
      <div class="flex max-h-52 flex-wrap gap-1 overflow-y-auto">
        <UiButton
          v-for="(edge, index) in graph.edges"
          :key="index"
          size="sm"
          :variant="active === index ? 'primary' : 'ghost'"
          :aria-label="caption(edge.source, edge.target)"
          :aria-pressed="active === index"
          @click="select(index)"
          >{{ caption(edge.source, edge.target)
          }}<template v-if="!hypothesis">
            · {{ edge.count }}</template
          ></UiButton
        >
      </div>
    </template>
  </div>
</template>
