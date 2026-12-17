<script setup lang="ts">
import {
  discoveryDefaults,
  type ProcessTemplate,
} from "~/utils/analytics/process";
const emit = defineEmits<{ apply: [template: ProcessTemplate] }>();
const { t } = useI18n();
const api = useAnalyticalApi();
const entries = shallowRef<Awaited<ReturnType<typeof api.templates>>>([]);
const state = ref<"idle" | "empty" | "failed" | "ready">("idle");
let epoch = 0;
const clear = () => {
  epoch++;
  api.cancel();
  entries.value = [];
  state.value = "idle";
};
const load = async () => {
  clear();
  const ticket = epoch;
  try {
    const items = await api.templates();
    if (ticket !== epoch) return;
    entries.value = items.filter((item) => item.process);
    state.value = entries.value.length ? "ready" : "empty";
  } catch {
    if (ticket === epoch) state.value = "failed";
  }
};
onMounted(() => window.addEventListener("pengolo-access-invalidated", clear));
onDeactivated(clear);
onBeforeUnmount(() => {
  clear();
  window.removeEventListener("pengolo-access-invalidated", clear);
});
const apply = (template: ProcessTemplate) => {
  emit("apply", template);
  clear();
};
</script>
<template>
  <details>
    <summary class="cursor-pointer">{{ t("process.templates") }}</summary>
    <div class="grid gap-3 py-3">
      <p class="text-sm text-muted">{{ t("process.review") }}</p>
      <UiButton variant="secondary" :action="load">{{
        t("process.proposals")
      }}</UiButton>
      <p v-if="state === 'empty' || state === 'failed'" role="status">
        {{ t("analytics." + state) }}
      </p>
      <div v-for="(entry, index) in entries" :key="index">
        <template v-if="entry.process">
          <h4 class="ui-heading-section">{{ entry.definition.title }}</h4>
          <p>{{ entry.provider }} · {{ entry.version }}</p>
          <p class="break-all">
            {{ entry.process.method }} · {{ entry.process.version }}
          </p>
          <p
            v-for="role in entry.process.roles"
            :key="role.role"
            class="break-all"
          >
            {{ role.role }} → {{ role.field }}
          </p>
          <p
            v-for="(value, key) in discoveryDefaults(entry.process)"
            :key="key"
            class="break-all"
          >
            {{ key }} · {{ value }}
          </p>
          <UiButton variant="secondary" @click="apply(entry.process)">{{
            t("process.apply")
          }}</UiButton>
        </template>
      </div>
    </div>
  </details>
</template>
