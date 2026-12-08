<script setup lang="ts">
import type { Tone } from "../types";

defineProps<{ tone: Tone }>();
</script>

<template>
  <span aria-hidden="true" class="ui-status-icon" :data-tone="tone" />
</template>

<style>
.ui-status-icon {
  display: inline-block;
  flex: 0 0 auto;
  inline-size: 1rem;
  block-size: 1rem;
  background-color: currentColor;
  mask: var(--ui-status-icon) center / contain no-repeat;
}

.ui-status-icon[data-tone="neutral"],
.ui-status-icon[data-tone="info"] {
  --ui-status-icon: url("@carbon/icons/svg/32/information--filled.svg");
  color: var(--ui-info);
}

.ui-status-icon[data-tone="success"] {
  --ui-status-icon: url("@carbon/icons/svg/16/checkmark--filled.svg");
  color: var(--ui-success);
}

.ui-status-icon[data-tone="warning"] {
  --ui-status-icon: url("@carbon/icons/svg/32/warning--alt--filled.svg");
  color: var(--ui-warning);
}

.ui-status-icon[data-tone="danger"] {
  --ui-status-icon: url("@carbon/icons/svg/16/error--filled.svg");
  color: var(--ui-danger);
}
</style>
