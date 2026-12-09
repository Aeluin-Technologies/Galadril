<script setup lang="ts">
import type { CausalRelationId } from "./fixtures";
import { causalRelations } from "./fixtures";

defineProps<{
  selected: CausalRelationId;
  values?: Partial<Record<CausalRelationId, string>>;
  outcome?: string;
}>();
const emit = defineEmits<{ select: [id: CausalRelationId] }>();
</script>

<template>
  <div class="relationship-canvas">
    <ul class="relationship-inputs">
      <li
        v-for="relation in causalRelations"
        :key="relation.id"
        class="relationship-row"
      >
        <UiButton
          class="relationship-node"
          align="start"
          variant="ghost"
          :aria-pressed="selected === relation.id"
          @click="emit('select', relation.id)"
        >
          <span class="grid gap-1">
            <span class="font-semibold">{{ relation.from }}</span>
            <span class="text-ui-meta text-muted">{{
              values?.[relation.id] ?? relation.lag
            }}</span>
          </span>
        </UiButton>
        <span
          class="relationship-edge"
          :class="{
            'relationship-edge--observed':
              relation.kind === 'Observed association',
            'relationship-edge--selected': relation.id === selected,
          }"
          aria-hidden="true"
        />
      </li>
    </ul>
    <div class="relationship-output">
      <span class="text-ui-meta text-muted">Outcome</span>
      <strong class="text-ui">{{ causalRelations[0]?.to }}</strong>
      <span v-if="outcome" class="text-ui-title tabular-nums">{{
        outcome
      }}</span>
    </div>
  </div>
</template>

<style scoped>
.relationship-canvas {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(6rem, 0.6fr);
  align-items: center;
  min-block-size: 19rem;
  padding: clamp(0.5rem, 1.5vw, 2rem);
  background-color: var(--ui-canvas);
  background-image: radial-gradient(var(--ui-border) 1px, transparent 1px);
  background-size: 1rem 1rem;
}
.relationship-inputs {
  display: grid;
}
.relationship-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(1rem, 0.37fr);
  align-items: center;
  min-block-size: 4.5rem;
}
.relationship-node {
  inline-size: 100%;
  min-block-size: 3.5rem;
  border: 1px solid var(--ui-border);
  background-color: var(--ui-surface);
  color: var(--ui-foreground);
}
.relationship-edge {
  position: relative;
  display: flex;
  align-self: stretch;
  align-items: center;
  margin-inline-end: 0.5rem;
  color: var(--ui-muted);
}
.relationship-edge::before {
  flex: 1;
  border-block-start: 1px solid currentColor;
  content: "";
}
.relationship-edge::after {
  position: absolute;
  inset-inline-end: 0;
  inline-size: 0;
  border-inline-end: 1px solid currentColor;
  content: "";
}
.relationship-row:first-child .relationship-edge::after {
  inset-block: 50% 0;
}
.relationship-row:last-child .relationship-edge::after {
  inset-block: 0 50%;
}
.relationship-row:nth-child(2) .relationship-edge::after {
  inset-block: 0;
}
.relationship-row:nth-child(2) .relationship-edge::before {
  margin-inline-end: -0.5rem;
}
.relationship-output::before {
  position: absolute;
  inset-inline-start: -0.4rem;
  inset-block-start: calc(50% - 0.22rem);
  border-block: 0.22rem solid transparent;
  border-inline-start: 0.35rem solid currentColor;
  content: "";
}
.relationship-edge--observed::before {
  border-block-start-style: dashed;
}
.relationship-edge--selected {
  color: var(--ui-primary-foreground);
}
.relationship-output {
  position: relative;
  display: grid;
  gap: var(--ui-space-03);
  border: 1px solid var(--ui-border);
  padding: var(--ui-space-03);
  background-color: var(--ui-surface);
}
</style>
