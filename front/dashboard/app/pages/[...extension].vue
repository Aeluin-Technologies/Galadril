<script setup lang="ts">
import { extensionRoute } from "~/utils/extension-route";
const { entries } = useNuxtApp().$extensionUi;
const route = useRoute();
const selection = computed(() => {
  const matches = entries.value.filter(
    ({ entry }) =>
      extensionRoute(entry.route, route.path) ||
      entry.aliases?.some((pattern) => extensionRoute(pattern, route.path)),
  );
  return matches.length === 1 ? matches[0] : undefined;
});
const ready = ref(false);
onNuxtReady(() => {
  ready.value = true;
});
watch(
  () => (ready.value ? selection.value : undefined),
  (current) => {
    if (current?.entry.kind === "settings") {
      void navigateTo(
        {
          path: "/marketplace",
          query: {
            view: "installations",
            plugin: current.release.capabilityId,
            version: current.release.version,
            configure: current.entry.id,
            ...(current.entry.route === route.path
              ? {
                  code: route.query.code,
                  state: route.query.state,
                  error: route.query.error,
                }
              : {}),
          },
        },
        { replace: true },
      );
    }
  },
  { immediate: true },
);
useHead({ meta: [{ name: "referrer", content: "no-referrer" }] });
</script>
<template>
  <section class="studio-extension-page">
    <ExtensionHost
      v-if="selection && selection.entry.kind !== 'settings'"
      :key="selection.key"
      :release="selection.release"
      :entry="selection.entry"
    />
    <UiAlert v-else-if="!selection" tone="warning">{{
      $t("pipeline.plugins.resourcesError")
    }}</UiAlert>
  </section>
</template>
