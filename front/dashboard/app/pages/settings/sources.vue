<script setup lang="ts">
import Editor from "~/components/Acquisition/Editor.vue";
import SourceCard from "~/components/Acquisition/Source.vue";
import type { Source, Transition } from "~/utils/acquisition";

definePageMeta({ middleware: ["administrator"] });
const { t } = useI18n();
useHead({ title: () => t("sources.title") });
const { view, busy, message, edit, confirm, run } = useAcquisition();
const items = computed(() =>
  view.value?.items.filter((item) => item.state !== "deleted"),
);
const dismiss = () => {
  if (busy.value) return;
  edit.value = undefined;
  confirm.value = undefined;
  message.value = "";
};
const open = (source?: Source) => {
  if (source && !source.spec) return;
  message.value = "";
  edit.value = { source };
};
const apply = (id: string, action: Transition) => {
  message.value = "";
  if (action === "delete" || action === "revoke")
    confirm.value = { id, action };
  else void run({ id, action });
};
</script>
<template>
  <section
    class="h-full min-h-0 overflow-y-auto bg-canvas"
    :aria-label="t('sources.title')"
  >
    <div class="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-8 lg:py-10">
      <NuxtLink class="text-ui text-accent" to="/settings/sso">{{
        t("administration.copy.administration")
      }}</NuxtLink>
      <header class="flex flex-wrap items-start justify-between gap-4">
        <div class="max-w-2xl">
          <h1 class="text-2xl font-semibold text-foreground">
            {{ t("sources.title") }}
          </h1>
          <p class="mt-2 text-muted">{{ t("sources.intro") }}</p>
          <p v-if="items?.length" class="mt-2 text-ui text-muted">
            {{ t("sources.declaration") }}
          </p>
        </div>
        <div class="flex flex-wrap gap-2">
          <UiButton
            variant="secondary"
            :loading="busy && !edit && !confirm"
            @click="run()"
            >{{ t("sources.refresh") }}</UiButton
          >
          <UiButton v-if="view" :disabled="busy" @click="open()">{{
            t("sources.new")
          }}</UiButton>
        </div>
      </header>
      <UiAlert
        v-if="message && !edit && !confirm"
        :tone="['queued', 'saved'].includes(message) ? 'success' : 'danger'"
        >{{ t(`sources.${message}`) }}</UiAlert
      >
      <p v-if="busy && !view" role="status">{{ t("sources.loading") }}</p>
      <p v-else-if="items && !items.length">{{ t("sources.empty") }}</p>
      <SourceCard
        v-for="item in items"
        :key="item.id"
        :source="item"
        :busy="busy"
        @edit="open(item)"
        @transition="apply(item.id, $event)"
      />
      <UiDialog
        :open="!!edit"
        presentation="tearsheet"
        size="wide"
        :title="t(edit?.source ? 'sources.edit' : 'sources.new')"
        :description="t('sources.formHelp')"
        :close-label="t('sources.close')"
        :dismissible="!busy"
        @update:open="dismiss"
      >
        <Editor
          v-if="edit && view"
          :view="view"
          :source="edit.source"
          :busy="busy"
          :error="message"
          @save="run"
        />
      </UiDialog>
      <UiDialog
        v-if="confirm"
        open
        :title="t(`sources.action.${confirm.action}`)"
        :close-label="t('sources.close')"
        :dismissible="!busy"
        @update:open="dismiss"
      >
        <p class="break-all">
          {{ t(`sources.confirm.${confirm.action}`, { id: confirm.id }) }}
        </p>
        <UiAlert v-if="message" tone="danger">{{
          t(`sources.${message}`)
        }}</UiAlert>
        <template #footer>
          <UiButton variant="ghost" :disabled="busy" @click="dismiss">{{
            t("sources.cancel")
          }}</UiButton>
          <UiButton variant="danger" :loading="busy" @click="run(confirm)">{{
            t(`sources.action.${confirm.action}`)
          }}</UiButton>
        </template>
      </UiDialog>
    </div>
  </section>
</template>
