<script setup lang="ts">
import StatusIcon from "../internal/StatusIcon.vue";
import type { Tone } from "../types";

withDefaults(defineProps<{ title?: string; tone?: Tone }>(), { tone: "info" });
const variants: Record<Tone, string> = {
  neutral: "cds--inline-notification--info",
  info: "cds--inline-notification--info",
  success: "cds--inline-notification--success",
  warning: "cds--inline-notification--warning-alt",
  danger: "cds--inline-notification--error",
};
</script>

<template>
  <div
    data-ui="alert"
    :role="tone === 'danger' ? 'alert' : 'status'"
    class="cds--inline-notification cds--inline-notification--low-contrast ui-inline-notification"
    :class="variants[tone]"
  >
    <div class="cds--inline-notification__details">
      <StatusIcon class="cds--inline-notification__icon" :tone="tone" />
      <div class="cds--inline-notification__text-wrapper">
        <p v-if="title" class="cds--inline-notification__title">{{ title }}</p>
        <div v-if="$slots.default" class="cds--inline-notification__subtitle">
          <slot />
        </div>
      </div>
    </div>
  </div>
</template>
