<script setup lang="ts">
import type { MeasureDraft } from "~/utils/optimization";
import type { ScenarioPlan } from "~/utils/scenario";
defineProps<{ plan: ScenarioPlan }>();
const m = defineModel<MeasureDraft>({ required: true });
const { t } = useI18n();
const options = (items: string[]) =>
  items.map((value) => ({ value, label: t("optimization." + value) }));
</script>
<template>
  <UiSelect
    v-model="m.metric"
    :options="
      [...plan.observe, 'cost'].map((value) => ({ value, label: value }))
    "
    :label="t('optimization.metric')"
  />
  <details>
    <summary class="cursor-pointer">{{ t("optimization.measure") }}</summary>
    <div class="grid gap-2">
      <UiSelect
        v-model="m.level"
        :options="[
          { value: '', label: t('scenario.all') },
          ...plan.levels.map((l) => ({
            value: String(l),
            label: t('scenario.depth', { n: l }),
          })),
        ]"
        :label="t('optimization.level')"
      />
      <UiInput v-model="m.node" :label="t('optimization.node')" />
      <UiInput v-model="m.tick" :label="t('optimization.tick')" />
      <UiSelect
        v-model="m.aggregate"
        :options="options(['mean', 'min', 'max'])"
        :label="t('optimization.aggregate')"
      />
      <UiSelect
        v-model="m.statistic"
        :options="options(['mean', 'min', 'max', 'success'])"
        :label="t('optimization.statistic')"
      />
      <template v-if="m.statistic === 'success'">
        <UiSelect
          v-model="m.op"
          :options="
            ['le', 'ge'].map((value) => ({
              value,
              label: t('scenario.' + value),
            }))
          "
          :label="t('scenario.op')"
        />
        <UiInput v-model="m.threshold" :label="t('scenario.threshold')" />
      </template>
    </div>
  </details>
</template>
