<script setup lang="ts">
const props = defineProps<{ icon?: string }>();
const icons = new Set(["settings", "document", "data", "connection", "chart"]);
const icon = computed(() =>
  props.icon && icons.has(props.icon) ? props.icon : "package",
);
</script>

<template>
  <span aria-hidden="true" class="marketplace-product-icon">
    <span class="marketplace-icon" :class="`marketplace-icon--${icon}`" />
  </span>
</template>
