<script setup lang="ts">
import { record, text } from "../../../shared/records.ts";
import { pengoloOperation, pengoloRequest } from "~/utils/pengolo-api";
import { usePengoloLibrary } from "~/stores/usePengoloLibrary";

const props = defineProps<{ workspaceId: string; disabled: boolean }>();
const emit = defineEmits<{ denied: []; upload: [busy: boolean] }>();
const value = defineModel<string>({ required: true });
const { session } = useAccount();
const library = usePengoloLibrary();
const project = props.workspaceId.startsWith("project:")
  ? props.workspaceId.slice(8).replaceAll("-", "")
  : null;
const choices = shallowRef<{ id: string; name: string }[]>();
const cursor = ref<string>();
const picker = useTemplateRef<{ open: () => void }>("picker");
const pending = ref(false);
const failed = ref(false);
const request = new AbortController();
const clear = () => {
  request.abort();
  choices.value = undefined;
};
onBeforeUnmount(clear);
onDeactivated(clear);
const add = (id: string) => {
  if (!/^[a-f0-9]{32}$/.test(id)) throw new Error("Invalid file");
  const ids = new Set(
    value.value
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean),
  );
  ids.add(id);
  value.value = [...ids].join(", ");
  choices.value = undefined;
};
const browse = async (more = false) => {
  if (props.disabled || pending.value) return;
  pending.value = true;
  failed.value = false;
  try {
    const result = record(
      await pengoloRequest<unknown>(
        pengoloOperation("Library"),
        { project, search: "", after: more ? cursor.value : null },
        request.signal,
      ),
    );
    if (request.signal.aborted) return;
    const items: unknown = result.items;
    if (!Array.isArray(items) || items.length > 50)
      throw new Error("Invalid page");
    cursor.value = result.after === null ? undefined : text(result.after);
    choices.value = items.flatMap((raw: unknown) => {
      const item = record(raw);
      const data = record(item.data);
      if (
        item.ownerId !== session.value?.subject ||
        item.projectId !== project ||
        data.status !== "ready" ||
        data.temporarySession !== null
      )
        return [];
      const id = text(item.id);
      if (!/^[a-f0-9]{32}$/.test(id)) throw new Error("Invalid file");
      return [{ id, name: text(data.name) }];
    });
  } catch {
    if (!request.signal.aborted) emit("denied");
  } finally {
    pending.value = false;
  }
};
const { accept, description } = useUploadFormats(
  () => project,
  () => false,
  () => !props.disabled,
);
const upload = async (files: File[]) => {
  if (!files.length || pending.value || props.disabled) return;
  if (files.length > 32) {
    failed.value = true;
    return;
  }
  const workspace = props.workspaceId;
  pending.value = true;
  failed.value = false;
  emit("upload", true);
  try {
    const results = await Promise.allSettled(
      files.map((file) =>
        library.upload(file, project, null, (ready) => {
          if (!request.signal.aborted && workspace === props.workspaceId)
            add(ready.id);
        }),
      ),
    );
    if (!request.signal.aborted)
      failed.value = results.some((item) => item.status === "rejected");
  } catch {
    if (!request.signal.aborted) failed.value = true;
  } finally {
    pending.value = false;
    emit("upload", false);
  }
};
</script>
<template>
  <UiFileDrop
    :label="$t('transfers.drop')"
    :disabled="disabled || pending"
    @files="upload"
    ><div class="studio-extension-group">
      <div class="studio-extension-actions">
        <UiButton
          variant="secondary"
          :disabled="disabled || pending"
          @click="browse()"
          >{{ $t("instances.library") }}</UiButton
        >
        <UiButton
          variant="secondary"
          :disabled="disabled || pending"
          @click="picker?.open()"
          >{{ $t("instances.upload") }}</UiButton
        >
        <UploadPicker
          ref="picker"
          :label="$t('instances.upload')"
          :accept="accept"
          @files="upload"
        />
      </div>
      <p class="studio-extension-description">
        {{ $t("instances.uploadHelp") }}<br v-if="description" />{{
          description
        }}
      </p>
      <p v-if="pending" role="status">{{ $t("extensionUi.loading") }}</p>
      <UiAlert v-if="failed" tone="danger">{{
        $t("instances.uploadError")
      }}</UiAlert>
      <template v-if="choices">
        <p v-if="!choices.length" role="status">
          {{ $t("extensionUi.noResults") }}
        </p>
        <UiButton
          v-for="item in choices"
          :key="item.id"
          variant="ghost"
          :disabled="disabled || pending"
          @click="add(item.id)"
          ><bdi class="studio-extension-value"
            >{{ item.name }} · {{ item.id }}</bdi
          ></UiButton
        >
        <UiButton
          v-if="cursor"
          variant="secondary"
          :disabled="disabled || pending"
          @click="browse(true)"
          >{{ $t("instances.more") }}</UiButton
        >
      </template>
    </div></UiFileDrop
  >
</template>
