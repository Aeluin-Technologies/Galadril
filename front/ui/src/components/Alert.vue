<script setup lang="ts">
import { onMounted } from "vue";
import type { Tone } from "../types";

withDefaults(defineProps<{ title?: string; tone?: Tone }>(), { tone: "info" });
onMounted(
  () =>
    import("@carbon/web-components/es/components/notification/inline-notification.js"),
);

const kinds: Record<Tone, string> = {
  neutral: "info",
  info: "info",
  success: "success",
  warning: "warning-alt",
  danger: "error",
};
</script>

<template>
  <component
    :is="'cds-inline-notification'"
    data-ui="alert"
    :role="tone === 'danger' ? 'alert' : 'status'"
    :kind="kinds[tone]"
    :title.prop="title ?? ''"
    low-contrast
    hide-close-button
  >
    <div v-if="$slots.default" v-bind="{ slot: 'subtitle' }"><slot /></div>
  </component>
</template>
