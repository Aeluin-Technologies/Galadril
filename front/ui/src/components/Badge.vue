<script setup lang="ts">
import { onMounted } from "vue";
import StatusIcon from "../internal/StatusIcon.vue";
import type { Tone } from "../types";

withDefaults(defineProps<{ tone?: Tone; variant?: "tag" | "status" }>(), {
  tone: "neutral",
  variant: "tag",
});
onMounted(() => import("@carbon/web-components/es/components/tag/tag.js"));
const tags: Record<Tone, string> = {
  neutral: "gray",
  info: "blue",
  success: "green",
  warning: "warm-gray",
  danger: "red",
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
  <component v-else :is="'cds-tag'" data-ui="badge" :type="tags[tone]">
    <slot />
  </component>
</template>
