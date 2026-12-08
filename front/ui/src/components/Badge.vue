<script setup lang="ts">
import StatusIcon from "../internal/StatusIcon.vue";
import type { Tone } from "../types";

withDefaults(defineProps<{ tone?: Tone; variant?: "tag" | "status" }>(), {
  tone: "neutral",
  variant: "tag",
});
const tags: Record<Tone, string> = {
  neutral: "cds--tag--gray",
  info: "cds--tag--blue",
  success: "cds--tag--green",
  warning: "cds--tag--warm-gray",
  danger: "cds--tag--red",
};
</script>

<template>
  <span
    v-if="variant === 'status'"
    data-ui="badge"
    class="inline-flex items-center gap-2 text-ui text-foreground"
  >
    <StatusIcon v-if="tone !== 'neutral'" :tone="tone" />
    <slot />
  </span>
  <span v-else data-ui="badge" class="cds--tag" :class="tags[tone]">
    <slot />
  </span>
</template>
