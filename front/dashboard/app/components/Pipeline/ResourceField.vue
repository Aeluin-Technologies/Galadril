<script setup lang="ts">
import { resourceOptions, type PluginBlock } from "~/utils/plugin-blocks";
const value = defineModel<string>({ required: true });
const props = defineProps<{
  capability: PluginBlock;
  label: string;
  help?: string;
  revision: string;
}>();
const api = useExtensionApi(
  props.capability.id,
  props.capability.pluginVersion,
  props.revision,
);
const options = ref<Array<{ value: string; label: string }>>([]);
const failed = ref(false);
const loading = ref(false);
let epoch = 0;
let active = false;
async function load() {
  const own = ++epoch;
  loading.value = true;
  failed.value = false;
  try {
    const choices = resourceOptions(
      await api.operation({ operation: "resource_options" }),
    );
    if (own === epoch) options.value = choices;
  } catch {
    if (own === epoch) failed.value = true;
  } finally {
    if (own === epoch) loading.value = false;
  }
}
const start = () => {
  if (active) return;
  active = true;
  void load();
};
const stop = () => {
  active = false;
  epoch++;
  api.cancel();
  options.value = [];
  loading.value = false;
  failed.value = false;
};
onMounted(start);
onActivated(start);
onDeactivated(stop);
onBeforeUnmount(stop);
</script>
<template>
  <div class="ui-resource-field">
    <UiSelect
      v-model="value"
      :label="label"
      :help="help"
      :disabled="loading"
      :options="options"
    />
    <p v-if="loading" role="status" class="ui-link-source">
      {{ $t("pipeline.plugins.resourcesLoading") }}
    </p>
    <UiAlert v-if="failed" tone="danger"
      >{{ $t("pipeline.plugins.resourcesError")
      }}<UiButton variant="ghost" :action="load">{{
        $t("pipeline.plugins.retry")
      }}</UiButton></UiAlert
    >
  </div>
</template>
