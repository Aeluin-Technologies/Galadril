<script setup lang="ts">
import type { GolSourceFile } from "../../../../app/types/ontology";
import { compareSources } from "../../../../app/utils/ontology-source-comparison";

const props = defineProps<{
  before: readonly GolSourceFile[];
  after: readonly GolSourceFile[];
}>();

const comparison = computed(() => compareSources(props.before, props.after));
const panes = [
  { key: "latest", title: "Base revision" },
  { key: "draft", title: "Proposed revision" },
] as const;
</script>

<template>
  <div class="grid min-w-0 gap-px bg-layer-border lg:grid-cols-2">
    <section
      v-for="pane in panes"
      :key="pane.key"
      :aria-label="pane.title"
      class="min-w-0 bg-layer"
    >
      <h3 class="border-b border-layer-border px-4 py-3 text-ui font-semibold">
        {{ pane.title }}
      </h3>
      <article v-for="file in comparison" :key="file.path">
        <h4 class="bg-canvas px-4 py-2 font-mono text-ui-meta">
          {{ file.path }}
        </h4>
        <p v-if="!file[pane.key]" class="p-4 text-ui text-muted">
          File absent in this revision.
        </p>
        <ol
          v-else-if="file.lines"
          role="list"
          class="max-h-96 overflow-auto font-mono text-ui-meta"
        >
          <li
            v-for="line in file.lines[pane.key]"
            :key="line.number"
            class="grid grid-cols-[3ch_2ch_minmax(0,1fr)] items-baseline gap-2 px-4 py-0.5"
            :class="{
              'bg-success-subtle text-success': line.change === 'added',
              'bg-danger-subtle text-danger': line.change === 'removed',
            }"
            :data-change="line.change"
          >
            <span class="sr-only"
              >{{ line.change }} line {{ line.number }}</span
            >
            <span aria-hidden="true" class="text-end text-muted">{{
              line.number
            }}</span>
            <span aria-hidden="true">{{
              line.change === "added"
                ? "+"
                : line.change === "removed"
                  ? "−"
                  : ""
            }}</span>
            <code class="whitespace-pre-wrap break-words">{{ line.text }}</code>
          </li>
        </ol>
        <pre v-else class="max-h-96 overflow-auto p-4 text-ui-meta">{{
          file[pane.key]?.text
        }}</pre>
      </article>
    </section>
  </div>
</template>
