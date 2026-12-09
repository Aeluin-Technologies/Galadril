<script setup lang="ts">
defineProps<{ to: string }>();
onMounted(
  () => import("@carbon/web-components/es/components/tile/clickable-tile.js"),
);
</script>

<template>
  <NuxtLink :to="to" custom v-slot="{ href, navigate }">
    <component
      :is="'cds-clickable-tile'"
      :href="href"
      link-role="link"
      @click="navigate"
    >
      <slot />
    </component>
  </NuxtLink>
</template>
