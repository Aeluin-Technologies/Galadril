<script setup lang="ts">
/** Render server-admitted Library IDs only. The download checks file access again. */
defineProps<{ ids: string[] }>();
</script>
<template>
  <a
    v-for="id in ids"
    :key="id"
    :href="'/pengolo/files/' + id"
    rel="noreferrer"
    download
    :aria-label="$t('instances.download', { id })"
    ><UiBadge tone="info">{{ id }}</UiBadge></a
  >
</template>
