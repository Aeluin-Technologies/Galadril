<script setup lang="ts">
import type { Component } from "vue";

withDefaults(
  defineProps<{
    title?: string;
    value?: string;
    icon?: Component;
    trend?: string;
    size?: "sm" | "md" | "lg";
  }>(),
  {
    title: undefined,
    value: undefined,
    icon: undefined,
    trend: undefined,
    size: "md",
  },
);
</script>

<template>
  <UiCard as="div" class="widget-indicator">
    <dl class="widget-indicator__metric">
      <dt class="widget-indicator__label">
        {{ title }}
        <component
          :is="icon"
          v-if="icon"
          class="size-4 shrink-0 text-primary-foreground"
          aria-hidden="true"
        />
      </dt>
      <dd :class="size === 'sm' ? 'ui-heading-section' : 'ui-kpi-value'">
        {{ value }}
      </dd>
      <dd
        v-if="trend && trend !== 'Stable'"
        class="text-ui-meta font-semibold"
        :class="trend.startsWith('+') ? 'text-success' : 'text-danger'"
      >
        {{ trend }}{{ trend.includes("%") ? "" : "%" }}
      </dd>
    </dl>
  </UiCard>
</template>

<style scoped>
.widget-indicator {
  min-block-size: 100%;
  border: 0;
}

.widget-indicator__metric {
  display: grid;
  gap: var(--ui-space-03);
  overflow-wrap: anywhere;
}

.widget-indicator__label {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--ui-space-03);
  color: var(--cds-text-secondary);
}
</style>
