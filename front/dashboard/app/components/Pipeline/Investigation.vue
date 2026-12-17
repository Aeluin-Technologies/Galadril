<script setup lang="ts">
import { parseInvestigation, type Json } from "~/utils/pipeline";
const props = defineProps<{ params: Record<string, Json> }>();
const emit = defineEmits<{ update: [params: Record<string, Json>] }>();
const { t } = useI18n();
const persisted = computed(
  () => JSON.stringify(props.params.investigation, null, 2) ?? "",
);
const draft = ref(persisted.value);
watch(persisted, (text) => {
  draft.value = text;
});
const starter = () => {
  draft.value = JSON.stringify(
    {
      version: 1,
      variables: [
        { name: "x", feature: "Observation.x", lag: 1 },
        { name: "y", feature: "Observation.y" },
      ],
      treatment: "x",
      outcome: "y",
      graphs: [
        {
          name: "base",
          edges: [{ source: "x", target: "y" }],
          latent: [],
          assumptions: [
            "causal_sufficiency",
            "linear_additive",
            "independent_errors",
          ],
        },
      ],
      control: 0,
      intervention: 1,
      scales: [1],
      discovery_lag: 0,
      resamples: 64,
      seed: 0,
    },
    null,
    2,
  );
};
const parsed = computed(() => {
  try {
    return parseInvestigation(draft.value);
  } catch {
    return undefined;
  }
});
const update = (key: string, value: string | undefined) => {
  emit(
    "update",
    value
      ? { ...props.params, [key]: value }
      : Object.fromEntries(
          Object.entries(props.params).filter(([field]) => field !== key),
        ),
  );
};
const reset = () => {
  const next = { ...props.params };
  delete next.investigation;
  emit("update", next);
};
</script>
<template>
  <details class="grid gap-3">
    <summary class="cursor-pointer">{{ t("study.edit") }}</summary>
    <div class="mt-3 grid gap-2">
      <UiInput
        v-for="key in ['target', 'bucket', 'lookback'] as const"
        :key="key"
        :label="
          key === 'lookback'
            ? t('pipeline.config.causal.lookback')
            : t(key === 'target' ? 'study.targetEntity' : 'study.bucket')
        "
        :model-value="String(params[key] ?? '')"
        @update:model-value="update(key, $event)"
      />
      <UiButton v-if="!draft" variant="ghost" @click="starter">{{
        t("study.starter")
      }}</UiButton>
      <UiTextarea
        v-model="draft"
        rows="18"
        :label="t('study.plan')"
        :help="t('study.help')"
      />
      <UiAlert v-if="draft && !parsed" tone="danger">{{
        t("study.invalid")
      }}</UiAlert>
      <p v-else-if="draft && draft === persisted" role="status">
        {{ t("study.applied") }}
      </p>
      <UiButton
        :disabled="!parsed || draft === persisted"
        @click="parsed && emit('update', { ...params, ...parsed })"
        >{{ t("study.apply") }}</UiButton
      >
      <UiButton v-if="persisted" variant="ghost" @click="reset">{{
        t("study.remove")
      }}</UiButton>
    </div>
  </details>
</template>
