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
const processReport = computed(() => {
  const { pipeline, step, run } = route.query;
  if (
    typeof pipeline === "string" &&
    typeof step === "string" &&
    typeof run === "string" &&
    pipeline &&
    step &&
    pipeline.length <= 256 &&
    step.length <= 128 &&
    /^[a-f0-9]{64}$/.test(run)
  )
    return { pipeline, step, run };
  return undefined;
});
const id = computed(() =>
  typeof route.query.id === "string" ? route.query.id : undefined,
);
const revision = computed(() =>
  typeof route.query.revision === "string" ? route.query.revision : undefined,
);
</script>
<template>
  <section
    v-if="enabled && processReport"
    class="grid min-w-0 gap-4 p-4 md:p-6"
  >
    <NuxtLink class="underline" to="/analytics">{{
      $t("analytics.title")
    }}</NuxtLink>
    <PipelinePartitionExplorer
      :key="processReport.run"
      v-bind="processReport"
      dashboard
    />
  </section>
  <AnalyticsWorkspace
    v-else-if="enabled"
    :id="id"
    :key="JSON.stringify([id, revision])"
    :revision="revision"
  />
  <div v-else class="grid gap-4 p-6">
    <p role="status">{{ $t("analytics.invalidated") }}</p>
    <UiButton @click="enabled = true">{{ $t("analytics.refresh") }}</UiButton>
  </div>
</template>
