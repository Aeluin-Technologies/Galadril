<script setup lang="ts">
import { ArrowUpTrayIcon, XMarkIcon } from "@heroicons/vue/24/outline";
import { rawUpload, type Destination } from "~/services/ingestion";
import { acceptedMime, UploadError } from "~/services/upload";
import { usePengoloLibrary } from "~/stores/usePengoloLibrary";
import { useUploads } from "~/stores/useUploads";
const props = defineProps<{ isOpen: boolean; destinations: Destination[] }>();
const emit = defineEmits<{ close: []; success: [] }>();
const { t } = useI18n();
const uploads = useUploads();
const library = usePengoloLibrary();
const picker = useTemplateRef<{ open: () => void }>("picker");
const selected = ref("0");
const files = shallowRef<File[]>([]);
const values = ref<string[]>([]);
const error = ref("");
const target = computed(() => props.destinations[Number(selected.value)]);
const options = computed(() =>
  props.destinations.map((item, index) => ({
    value: String(index),
    label:
      item.scope === "library"
        ? t("pengolo.copy.personal_library")
        : [item.destination, item.pipelineId, item.sourceId].join(" · "),
  })),
);
const formats = computed(() =>
  target.value?.formats
    .flatMap((format) =>
      format.extensions?.length
        ? format.extensions.map((ext) => "." + ext)
        : [format.mime],
    )
    .join(", "),
);
const issues = computed(() =>
  files.value.map((file) => {
    try {
      acceptedMime(
        file,
        target.value?.formats ?? [],
        target.value?.scope === "pipeline",
      );
      return "";
    } catch (error) {
      return error instanceof UploadError ? error.issue : "contract";
    }
  }),
);
const ready = computed(
  () =>
    target.value &&
    files.value.length > 0 &&
    !issues.value.some(Boolean) &&
    target.value.metadata.every((_, index) => {
      const value = values.value[index];
      return (
        value?.trim() &&
        !/\p{Cc}/u.test(value) &&
        new TextEncoder().encode(value).length <= 1024
      );
    }),
);
watch(selected, () => {
  values.value = [];
});
watch(
  () => props.isOpen,
  () => {
    files.value = [];
    values.value = [];
    error.value = "";
    selected.value = "0";
  },
);
const add = (batch: File[]) => {
  if (files.value.length + batch.length > 32) {
    error.value = t("transfers.errors.limit");
    return;
  }
  error.value = "";
  files.value = [...files.value, ...batch];
};
const submit = () => {
  const destination = target.value;
  if (!destination || !ready.value) return;
  if (
    files.value.length +
      uploads.rows.filter(
        (row) =>
          row.retryable ||
          ["queued", "hashing", "reserving", "uploading", "verifying"].includes(
            row.phase,
          ),
      ).length >
    32
  ) {
    error.value = t("transfers.errors.limit");
    return;
  }
  for (const file of files.value) {
    const onReady = () => emit("success");
    const plan =
      destination.scope === "library"
        ? library.personalPlan(destination, onReady)
        : rawUpload(destination, file.name, values.value, onReady);
    void uploads.submit(file, plan).catch(() => undefined);
  }
  emit("close");
};
</script>
<template>
  <UiDialog
    :open="isOpen"
    :title="t('storage.upload.modal_title')"
    @close="emit('close')"
  >
    <div v-if="target" class="grid min-w-0 gap-4">
      <UiSelect
        v-model="selected"
        :label="t('transfers.destination')"
        :options="options"
      />
      <UiFileDrop :label="t('transfers.drop')" @files="add">
        <div
          class="grid gap-2 border border-dashed border-border bg-canvas p-4"
        >
          <div class="flex flex-wrap items-center gap-3">
            <UiButton variant="secondary" @click="picker?.open()"
              ><ArrowUpTrayIcon class="size-4" aria-hidden="true" />{{
                t("transfers.choose")
              }}</UiButton
            >
            <span class="text-ui">{{ t("transfers.drop") }}</span>
          </div>
          <UploadPicker
            ref="picker"
            :label="t('transfers.choose')"
            :accept="formats"
            @files="add"
          />
          <p class="text-ui text-muted">
            {{
              t("transfers.formats", {
                formats,
                bytes: target.formats[0]?.maxBytes.toLocaleString(),
              })
            }}
          </p>
        </div>
      </UiFileDrop>
      <UiAlert v-if="error" tone="danger">{{ error }}</UiAlert>
      <ul v-if="files.length" class="divide-y divide-border">
        <li
          v-for="(file, index) in files"
          :key="index"
          class="flex items-center justify-between gap-3 py-1 text-ui"
        >
          <div class="min-w-0 break-all">
            <bdi>{{ file.name }}</bdi>
            <p v-if="issues[index]" role="alert" class="text-danger">
              {{ t("transfers.errors." + issues[index]) }}
            </p>
          </div>
          <UiIconButton
            :label="t('transfers.remove', { name: file.name })"
            :icon="XMarkIcon"
            @click="files = files.filter((_, i) => i !== index)"
          />
        </li>
      </ul>
      <UiInput
        v-for="(key, index) in target.metadata"
        :key="key"
        v-model="values[index]"
        required
        :label="key"
      />
      <details class="text-ui text-muted">
        <summary>{{ t("transfers.details") }}</summary>
        <p v-if="target.revisionId" class="break-all">
          {{ t("transfers.revision", { revision: target.revisionId }) }}
        </p>
        <p v-if="target.effects.length">{{ target.effects.join(" · ") }}</p>
      </details>
    </div>
    <template #footer>
      <UiButton variant="ghost" @click="emit('close')">{{
        t("transfers.cancel")
      }}</UiButton>
      <UiButton :disabled="!ready" variant="primary" @click="submit">{{
        t("transfers.upload")
      }}</UiButton>
    </template>
  </UiDialog>
</template>
