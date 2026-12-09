<script setup lang="ts">
import type { Tone } from "@galadril/ui/types";

defineProps<{ start: number; duration: number; total: number; tone: Tone }>();
</script>

<template>
  <div class="relative h-3 bg-surface-muted" aria-hidden="true">
    <div
      v-if="duration && total"
      class="timing-span absolute inset-y-0"
      :data-tone="tone"
      :style="{
        insetInlineStart: `${(start / total) * 100}%`,
        inlineSize: `${(duration / total) * 100}%`,
      }"
    ></div>
  </div>
</template>

<style scoped>
.timing-span {
  background: var(--cds-support-info);
}
.timing-span[data-tone="success"] {
  background: var(--cds-support-success);
}
.timing-span[data-tone="danger"] {
  background: var(--cds-support-error);
}
.timing-span[data-tone="warning"] {
  background: var(--cds-support-warning);
}
</style>
