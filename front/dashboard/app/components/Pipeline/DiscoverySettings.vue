<script setup lang="ts">
import type { Json } from "~/utils/pipeline";
import { settings } from "~/utils/partition";

const discovery = defineModel<Record<string, Json>>({ required: true });
const { t } = useI18n();
const parameters = computed(() => settings(discovery.value.parameters));
const name = ref("");
const type = ref("number");
const value = ref<string | number>("");
const pattern = "[A-Za-z_][A-Za-z_0-9]{0,127}";
const validName = new RegExp("^" + pattern + "$");
const available = computed(
  () =>
    validName.test(name.value) &&
    !Object.hasOwn(parameters.value, name.value) &&
    Object.keys(parameters.value).length < 16,
);
const input = computed(() => {
  const raw = String(value.value);
  if (!raw || raw.length > 128) return null;
  if (type.value === "number")
    return Number.isFinite(Number(raw)) ? Number(raw) : null;
  if (type.value === "boolean") return raw === "true";
  return raw;
});
watch(type, () => {
  value.value = type.value === "boolean" ? "true" : "";
});
const update = (key: string, next: Json) => {
  discovery.value = { ...discovery.value, [key]: next };
};
const add = () => {
  if (!available.value || input.value === null) return;
  update("parameters", { ...parameters.value, [name.value]: input.value });
  name.value = "";
  value.value = type.value === "boolean" ? "true" : "";
};
const remove = (key: string) => {
  const entries = Object.entries(parameters.value);
  update("parameters", Object.fromEntries(entries.filter(([k]) => k !== key)));
};
</script>
<template>
  <section class="grid min-w-0 gap-3 border-s-2 border-layer-border ps-3">
    <p class="text-sm text-muted">{{ t("pipeline.discovery.help") }}</p>
    <UiInput
      required
      :pattern="pattern"
      :label="t('pipeline.discovery.series')"
      :model-value="String(discovery.series ?? '')"
      @update:model-value="update('series', $event ?? '')"
    />
    <UiInput
      v-for="key in ['max_axes', 'max_depth', 'alpha']"
      :key="key"
      required
      type="number"
      :step="key === 'alpha' ? 'any' : 1"
      :min="key === 'alpha' ? Number.MIN_VALUE : 1"
      :max="key === 'alpha' ? 1 - Number.EPSILON / 2 : 12"
      :model-value="String(discovery[key] ?? (key === 'alpha' ? 0.05 : 2))"
      :label="t('pipeline.discovery.' + key)"
      @update:model-value="update(key, Number($event))"
    />
    <h4 class="ui-heading-section">{{ t("pipeline.discovery.parameters") }}</h4>
    <div
      v-for="(param, key) in parameters"
      :key="key"
      class="flex items-center justify-between gap-2"
    >
      <span class="break-all">{{ key }} · {{ JSON.stringify(param) }}</span>
      <UiButton variant="ghost" @click="remove(String(key))">{{
        t("pipeline.discovery.remove", { name: key })
      }}</UiButton>
    </div>
    <template v-if="Object.keys(parameters).length < 16">
      <UiInput
        v-model="name"
        :label="t('pipeline.discovery.name')"
        :error="
          name && !available ? t('pipeline.discovery.invalidName') : undefined
        "
      />
      <UiSelect
        v-model="type"
        :label="t('pipeline.discovery.type')"
        :options="
          ['number', 'string', 'boolean'].map((value) => ({
            value,
            label: t('pipeline.discovery.' + value),
          }))
        "
      />
      <UiSelect
        v-if="type === 'boolean'"
        v-model="value"
        :label="t('pipeline.discovery.value')"
        :options="
          ['true', 'false'].map((value) => ({
            value,
            label: t('pipeline.discovery.' + value),
          }))
        "
      />
      <UiInput
        v-else
        v-model="value"
        :label="t('pipeline.discovery.value')"
        :type="type === 'number' ? 'number' : 'text'"
        step="any"
        maxlength="128"
      />
      <UiButton
        variant="secondary"
        :disabled="!available || input === null"
        @click="add"
        >{{ t("pipeline.discovery.add") }}</UiButton
      >
    </template>
  </section>
</template>
