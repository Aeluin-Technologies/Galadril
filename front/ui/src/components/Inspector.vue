<script setup lang="ts">
import { onMounted, ref } from "vue";

defineProps<{ title: string; closeLabel?: string }>();
const open = defineModel<boolean>("open", { default: false });
const ready = ref(false);

onMounted(async () => {
  await import("@carbon/ibm-products-web-components/es/components/side-panel/side-panel.js");
  ready.value = true;
});
</script>

<template>
  <component
    :is="'c4p-side-panel'"
    v-if="ready"
    data-ui="inspector"
    :open.prop="open"
    :title="title"
    :close-icon-description="closeLabel ?? 'Close inspector'"
    placement="right"
    size="sm"
    prevent-close-on-click-outside
    @c4p-side-panel-closed="open = false"
  >
    <slot />
  </component>
</template>

<style>
@media (prefers-reduced-motion: reduce) {
  [data-ui="inspector"]::part(dialog) {
    animation: none;
    transition: none;
  }
}
</style>
