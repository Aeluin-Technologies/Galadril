<script setup lang="ts">
import { company } from "~/data/company";
import {
  coordinatesToPolygon,
  mainlandPolygon,
  projectCoordinate,
  siteCells,
} from "./geography";

defineProps<{ selected: readonly string[]; interactive: boolean }>();
const emit = defineEmits<{ select: [siteId: string] }>();
const cells = siteCells.flatMap((cell) => {
  const site = company.sites.find((candidate) => candidate.id === cell.siteId);
  return site ? [{ ...cell, site }] : [];
});
</script>

<template>
  <div
    class="grid items-center gap-4 sm:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]"
  >
    <svg
      viewBox="0 0 360 292"
      class="w-full max-h-80 bg-surface-muted"
      :role="interactive ? 'group' : 'img'"
      aria-label="France with H3 resolution 4 cells for the demo sites"
    >
      <polygon
        :points="mainlandPolygon"
        class="fill-surface stroke-border-control"
      />
      <g
        v-for="cell in cells"
        :key="cell.index"
        :role="interactive ? 'button' : undefined"
        :tabindex="interactive ? 0 : undefined"
        :aria-label="interactive ? `Select ${cell.city} on map` : undefined"
        :aria-pressed="interactive ? selected.includes(cell.siteId) : undefined"
        class="site"
        :class="{
          'site--interactive': interactive,
          'site--selected': selected.includes(cell.siteId),
        }"
        @click="interactive && emit('select', cell.siteId)"
        @keydown.enter.prevent="interactive && emit('select', cell.siteId)"
        @keydown.space.prevent="interactive && emit('select', cell.siteId)"
      >
        <polygon :points="coordinatesToPolygon(cell.boundary)" class="cell" />
        <g
          :transform="`translate(${projectCoordinate(cell.center).join(' ')})`"
        >
          <circle r="19" fill="transparent" />
          <circle r="3" class="fill-current" />
          <text x="12" y="5" class="fill-current text-[14px]">
            {{ cell.city }}
          </text>
        </g>
      </g>
    </svg>
    <ul class="divide-y divide-border border-y border-border text-ui">
      <li v-for="cell in cells" :key="cell.index" class="px-2 py-3">
        <button
          v-if="interactive"
          type="button"
          class="text-primary-foreground underline"
          :aria-pressed="selected.includes(cell.siteId)"
          @click="emit('select', cell.siteId)"
        >
          {{ cell.city }}
        </button>
        <span v-else>{{ cell.city }}</span>
        <span class="block font-mono text-ui-meta text-muted">{{
          cell.index
        }}</span>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.site {
  color: var(--ui-foreground);
}
.site--interactive {
  cursor: pointer;
}
.cell {
  fill: var(--ui-primary-subtle);
  stroke: var(--ui-primary-foreground);
}
.site:hover .cell,
.site:focus-visible .cell,
.site--selected .cell {
  fill: var(--ui-primary);
  stroke-width: 2;
}
.site:focus-visible {
  outline: 2px solid var(--ui-focus);
  outline-offset: 3px;
}
</style>
