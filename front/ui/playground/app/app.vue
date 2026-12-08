<script setup lang="ts">
const route = useRoute();
useHead(() => ({
  htmlAttrs: {
    "data-ui-theme": route.query.theme === "carbon" ? undefined : "galadril",
  },
}));
</script>

<template><NuxtPage /></template>
