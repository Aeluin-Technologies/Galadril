<script setup lang="ts">
import type { BusinessContext, ExtensionRelease } from "~/utils/extension-ui";
import type { DocumentTransfer } from "~/utils/plugin-instances";
const props = defineProps<{
  release: ExtensionRelease;
  context: BusinessContext;
  symbol: string;
  workspaceId: string;
  pending: boolean;
  creating: boolean;
}>();
const emit = defineEmits<{ denied: [] }>();
const uploading = defineModel<boolean>("uploading", { required: true });
const documents = defineModel<string>("documents", { required: true });
const transfer = defineModel<DocumentTransfer | undefined>("transfer");
const { releases } = useNuxtApp().$extensionUi;
const transfers = computed(() =>
  (props.context.documentImports ?? []).flatMap((rule) => {
    if (
      rule.target !== props.symbol ||
      rule.capabilityId === props.release.capabilityId
    )
      return [];
    const source = releases.value.find(
      (entry) =>
        entry.capabilityId === rule.capabilityId &&
        entry.version === rule.version,
    );
    if (
      !source?.frontend.businessContext?.documents ||
      !source.frontend.businessContext.roots.includes(rule.symbol)
    )
      return [];
    return [
      {
        release: source,
        symbol: rule.symbol,
        label: source.capabilityId + " · " + rule.symbol,
      },
    ];
  }),
);
const resetTransfer = () => {
  transfer.value = undefined;
  documents.value = "";
};
</script>
<template>
  <div class="studio-extension-group">
    <UiInput
      v-model="documents"
      :label="$t('instances.documents')"
      :help="$t('instances.ids')"
      :disabled="pending || uploading || !!transfer"
    />
    <template v-if="transfer">
      <p class="studio-extension-description">
        {{
          $t("instances.source", {
            source: transfer.capability_id,
            revision: transfer.expected_revision,
          })
        }}
      </p>
      <UiButton
        variant="secondary"
        :disabled="pending"
        @click="resetTransfer"
        >{{ $t("instances.unlink") }}</UiButton
      >
    </template>
    <template v-else>
      <ExtensionLibraryPicker
        v-model="documents"
        :workspace-id="workspaceId"
        :disabled="pending"
        @upload="uploading = $event"
        @denied="emit('denied')"
      />
      <template v-if="creating && !documents">
        <ExtensionReferencePicker
          v-for="source in transfers"
          :key="source.label"
          v-model="documents"
          :release="source.release"
          :workspace-id="workspaceId"
          :symbol="source.symbol"
          :label="source.label"
          :disabled="pending || uploading"
          transfer
          @import="transfer = $event"
          @denied="emit('denied')"
        />
      </template>
    </template>
  </div>
</template>
