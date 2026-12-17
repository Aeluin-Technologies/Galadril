<script setup lang="ts">
const route = useRoute();
const { session } = useAccount();
const enabled = ref(true);
const reset = () => {
  enabled.value = false;
};
watch([() => session.value?.tenant, () => session.value?.subject], reset);
onMounted(() => window.addEventListener("pengolo-access-invalidated", reset));
onBeforeUnmount(() =>
  window.removeEventListener("pengolo-access-invalidated", reset),
);
onDeactivated(reset);
onActivated(() => {
  enabled.value = true;
});
const id = computed(() =>
  typeof route.query.id === "string" ? route.query.id : undefined,
);
const revision = computed(() =>
  typeof route.query.revision === "string" ? route.query.revision : undefined,
);
</script>
<template>
  <AnalyticsWorkspace
    v-if="enabled"
    :id="id"
    :key="JSON.stringify([id, revision])"
    :revision="revision"
  />
  <div v-else class="grid gap-4 p-6">
    <p role="status">{{ $t("analytics.invalidated") }}</p>
    <UiButton @click="enabled = true">{{ $t("analytics.refresh") }}</UiButton>
  </div>
</template>
