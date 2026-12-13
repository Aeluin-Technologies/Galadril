<script setup lang="ts">
import { record, text } from "../../../shared/records.ts";
import { pengoloRequest } from "~/utils/pengolo-api";
import { projectWorkspace } from "~/utils/plugin-instances";
const props = defineProps<{ disabled: boolean; personal: string }>();
const value = defineModel<string>({ required: true });
const { t } = useI18n();
const projects = shallowRef<{ value: string; label: string }[]>();
const loading = ref(false);
const failed = ref(false);
let request: AbortController | undefined;
const clear = () => {
  request?.abort();
  request = undefined;
  loading.value = false;
  failed.value = false;
  projects.value = undefined;
};
watch(() => props.personal, clear, { flush: "sync" });
onBeforeUnmount(clear);
onDeactivated(clear);
const generate = () => {
  value.value = crypto.randomUUID();
};
const browse = async () => {
  if (props.disabled || loading.value) return;
  clear();
  const current = new AbortController();
  request = current;
  loading.value = true;
  try {
    const result = await pengoloRequest<unknown>(
      "query WorkspaceProjects {pengoloProjects{id data{name}}}",
      {},
      AbortSignal.any([current.signal, AbortSignal.timeout(10000)]),
    );
    if (current.signal.aborted) return;
    if (!Array.isArray(result)) throw new Error("Missing projects");
    projects.value = result.map((item: unknown) => {
      const row = record(item);
      return {
        value: projectWorkspace(text(row.id)),
        label: text(record(row.data).name),
      };
    });
  } catch {
    if (!current.signal.aborted) failed.value = true;
  } finally {
    if (current === request) loading.value = false;
  }
};
</script>
<template>
  <UiInput
    v-model="value"
    class="min-w-0"
    :label="t('instances.workspace')"
    :disabled="disabled"
    required
    :help="t('instances.workspaceHelp')"
    pattern="(project:)?[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}"
  />
  <UiButton variant="ghost" :disabled="disabled" @click="generate">{{
    t("instances.generate")
  }}</UiButton>
  <UiButton
    variant="ghost"
    :disabled="disabled"
    :loading="loading"
    @click="browse"
    >{{ t("instances.projects") }}</UiButton
  >
  <UiAlert v-if="failed" tone="danger">{{
    t("extensionUi.loadError")
  }}</UiAlert>
  <template v-if="projects">
    <UiSelect
      v-model="value"
      :disabled="disabled"
      :label="t('instances.project')"
      :options="[
        { value: personal, label: t('instances.personal') },
        ...projects,
      ]"
    />
    <p v-if="!projects.length" role="status">
      {{ t("extensionUi.noResults") }}
    </p>
  </template>
</template>
