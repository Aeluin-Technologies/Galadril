<script setup lang="ts">
import { ArrowUpTrayIcon, XMarkIcon } from "@heroicons/vue/24/outline";
import { useUploads } from "~/stores/useUploads";
const uploads = useUploads();
const { t } = useI18n();
const panel = useId();
const expanded = ref(false);
const region = useTemplateRef<HTMLElement>("region");
const collapse = () => {
  expanded.value = false;
  region.value?.querySelector("button")?.focus();
};
const errors = computed(
  () => uploads.rows.filter((row) => row.phase === "failed").length,
);
const cancellable = new Set(["queued", "hashing", "reserving", "uploading"]);
const current = computed(
  () =>
    uploads.rows.filter(
      (row) =>
        cancellable.has(row.phase) ||
        ["transferred", "verifying", "processing"].includes(row.phase),
    ).length,
);
const summary = computed(() =>
  t("transfers.summary", {
    count: uploads.rows.length,
    active: current.value,
    errors: errors.value,
  }),
);
</script>
<template>
  <section
    v-if="uploads.rows.length"
    ref="region"
    class="relative z-40 flex shrink-0 justify-end border-t border-border bg-surface"
    :aria-label="t('transfers.title')"
    @keydown.esc="collapse"
  >
    <UiButton
      variant="primary"
      :aria-label="summary"
      :tooltip="false"
      :aria-expanded="expanded"
      :aria-controls="panel"
      @click="expanded = !expanded"
    >
      <ArrowUpTrayIcon class="size-4" aria-hidden="true" /><span
        role="status"
        >{{ summary }}</span
      >
    </UiButton>
    <ul
      v-show="expanded"
      :id="panel"
      class="absolute bottom-full right-0 max-h-[55dvh] w-96 max-w-full divide-y divide-border overflow-auto border border-border bg-surface text-ui shadow-popover"
    >
      <li v-for="row in uploads.rows" :key="row.id" class="grid gap-2 p-3">
        <div class="flex items-center justify-between gap-2">
          <div class="min-w-0">
            <strong class="block break-all"
              ><bdi>{{ row.name }}</bdi></strong
            >
            <p class="break-words text-muted">{{ row.destination }}</p>
          </div>
          <UiButton
            v-if="cancellable.has(row.phase)"
            variant="ghost"
            :aria-label="t('transfers.cancelFile', { name: row.name })"
            @click="uploads.cancel(row.id)"
            >{{ t("transfers.cancel") }}</UiButton
          >
          <template
            v-else-if="!['transferred', 'verifying'].includes(row.phase)"
          >
            <UiButton
              v-if="row.retryable"
              variant="secondary"
              :aria-label="t('transfers.retryFile', { name: row.name })"
              @click="uploads.retry(row.id)"
              >{{ t("transfers.retry") }}</UiButton
            >
            <UiIconButton
              :label="t('transfers.dismiss', { name: row.name })"
              :icon="XMarkIcon"
              @click="uploads.dismiss(row.id)"
            />
          </template>
        </div>
        <p v-if="row.phase === 'failed'" role="alert" class="text-danger">
          {{ t("transfers.errors." + row.error) }}
        </p>
        <p v-else role="status">{{ t("transfers.phase." + row.phase) }}</p>
        <div
          v-if="row.phase === 'uploading' && row.loaded > 0"
          class="flex items-center gap-2"
        >
          <progress
            class="w-full"
            :aria-label="row.name"
            :max="row.size"
            :value="row.loaded"
          />
          <span>{{ Math.floor((row.loaded * 100) / row.size) }}%</span>
        </div>
      </li>
    </ul>
  </section>
</template>
