<script setup lang="ts">
import { onMounted, useId } from "vue";
withDefaults(
  defineProps<{
    title?: string;
    description?: string;
    as?: "section" | "article" | "form" | "div";
  }>(),
  { as: "section" },
);
const id = useId();
onMounted(() => import("@carbon/web-components/es/components/tile/tile.js"));
</script>

<template>
  <component
    :is="as"
    data-ui="card"
    :aria-labelledby="title ? id : undefined"
    class="ui-card min-w-0 border border-border text-foreground"
  >
    <component :is="'cds-tile'" class="ui-card__tile">
      <header
        v-if="title || $slots.actions"
        class="flex flex-wrap items-start justify-between gap-4 border-b border-border p-4"
      >
        <div class="min-w-0">
          <h2
            v-if="title"
            :id="id"
            class="text-ui-section font-semibold [overflow-wrap:anywhere]"
          >
            {{ title }}
          </h2>
          <p
            v-if="description"
            class="mt-1 text-ui text-muted [overflow-wrap:anywhere]"
          >
            {{ description }}
          </p>
        </div>
        <slot name="actions" />
      </header>
      <div v-if="$slots.default" class="p-4"><slot /></div>
      <footer v-if="$slots.footer" class="border-t border-border p-4">
        <slot name="footer" />
      </footer>
    </component>
  </component>
</template>
