<script setup lang="ts">
import type { ExtensionRelease, ExtensionEntry } from "~/utils/extension-ui";

const props = defineProps<{
  release: ExtensionRelease;
  entry: ExtensionEntry;
}>();
const { releases } = useNuxtApp().$extensionUi;
const current = computed(() =>
  releases.value.some(
    (item) =>
      item === props.release && item.frontend.entries.includes(props.entry),
  ),
);
const profile = computed(
  () =>
    props.entry.kind === "settings" && props.entry.id === "document_profile",
);
const consent = computed(
  () =>
    props.entry.kind === "settings" &&
    props.entry.route &&
    ["consent_providers", "consent_begin", "consent_complete"].every((action) =>
      props.release.frontend.actions.includes(action),
    ),
);
const refreshed = ref(0);
</script>
<template>
  <div v-if="current" class="studio-extension-surface studio-extension-stack">
    <UploadPublishedAction
      v-if="entry.kind === 'page'"
      :target="{
        capabilityId: release.capabilityId,
        capabilityVersion: release.version,
      }"
    />
    <ExtensionConsent
      v-if="!profile && consent"
      :release="release"
      :entry="entry"
      @connected="refreshed++"
    />
    <template v-if="profile">
      <ExtensionDocumentProfile
        v-if="release.frontend.businessContext"
        :context="release.frontend.businessContext"
        :release="release"
        :entry="entry"
      />
      <UiAlert v-else tone="danger">{{ $t("instances.unavailable") }}</UiAlert>
    </template>
    <ExtensionDeclarative
      v-else
      :key="refreshed"
      :release="release"
      :entry="entry"
    />
    <ExtensionInstances
      v-if="entry.kind === 'page' && release.frontend.businessContext"
      :context="release.frontend.businessContext"
      :entry-id="entry.id"
      :release="release"
    />
  </div>
</template>
