<script setup lang="ts">
import type {
  BusinessContext,
  ExtensionEntry,
  ExtensionRelease,
} from "~/utils/extension-ui";
const props = defineProps<{
  release: ExtensionRelease;
  entry: ExtensionEntry;
  context: BusinessContext;
}>();
const { t } = useI18n();
const { workspaceId, symbol, rows, cursor, execute, pending, status, schema } =
  usePluginInstances({
    get release() {
      return props.release;
    },
    get context() {
      return props.context;
    },
    get entryId() {
      return props.entry.target ?? "";
    },
  });
const selected = ref("");
const resource = computed(() =>
  rows.value.find((row) => row.id === selected.value),
);
watch(
  rows,
  () => {
    selected.value = "";
  },
  { flush: "sync" },
);

/** Only document-only private slots can appear here. Never dispatch a plugin action. */
const controls = computed(() => {
  const { entry, context } = props;
  if (
    !context.documents ||
    !context.roots.includes(symbol.value) ||
    entry.target !== symbol.value.toLowerCase() ||
    entry.action ||
    entry.loadAction ||
    entry.steps.length ||
    entry.children.length ||
    entry.when
  )
    return [];
  const controls = entry.fields.flatMap((field) => {
    const slot = context.vault.find((item) => item.slot === field.id);
    if (
      !slot ||
      slot.kind !== "private" ||
      !["create", "update", "document_inject"].every((p) =>
        slot.purposes.includes(p),
      ) ||
      slot.purposes.some(
        (p) =>
          ![
            "create",
            "update",
            "document_inject",
            "rotate",
            "revoke",
            "delete",
          ].includes(p),
      ) ||
      field.optionsAction ||
      field.when ||
      field.context ||
      field.multiple ||
      !(field.type === "text" || field.type === "boolean")
    )
      return [];
    return [{ field, slot }];
  });
  return controls.length === entry.fields.length ? controls : [];
});
</script>
<template>
  <UiCard :title="entry.title">
    <div v-if="controls.length" class="studio-extension-stack">
      <p v-if="entry.description" class="studio-extension-description">
        {{ entry.description }}
      </p>
      <form class="studio-extension-actions" @submit.prevent="execute('load')">
        <UiInput
          v-model="workspaceId"
          :label="t('instances.workspace')"
          :disabled="pending"
          required
          pattern="[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}"
        />
        <UiButton type="submit" :loading="pending">{{
          t("instances.load")
        }}</UiButton>
      </form>
      <UiAlert v-if="status !== 'idle'" tone="danger">{{
        t("instances." + status)
      }}</UiAlert>
      <p v-else-if="schema && !rows.length && !pending">
        {{ t("instances.noProfileRecords") }}
      </p>
      <div v-if="rows.length" class="studio-extension-actions">
        <UiButton
          v-for="row in rows"
          :key="row.id"
          :variant="selected === row.id ? 'primary' : 'secondary'"
          :aria-pressed="selected === row.id"
          :disabled="pending"
          @click="selected = row.id"
        >
          {{
            row.fields
              .filter((field) => field.value)
              .slice(0, 2)
              .map((field) => field.value.slice(0, 60))
              .join(" · ")
          }}
          <bdi>{{ row.id }}</bdi>
        </UiButton>
        <UiButton
          v-if="cursor"
          variant="ghost"
          :disabled="pending"
          @click="execute('more')"
          >{{ t("instances.more") }}</UiButton
        >
      </div>
      <template v-if="resource && !pending">
        <p class="studio-extension-description">
          {{ t("instances.profileHelp") }}
        </p>
        <ExtensionVault
          v-for="{ field, slot } in controls"
          :key="resource.id + slot.slot"
          :label="field.label"
          :toggle="field.type === 'boolean'"
          :slots="[slot]"
          :resource-id="resource.id"
          :workspace-id="workspaceId"
          :release="release"
        />
      </template>
    </div>
    <UiAlert v-else tone="danger">{{ t("instances.unavailable") }}</UiAlert>
  </UiCard>
</template>
