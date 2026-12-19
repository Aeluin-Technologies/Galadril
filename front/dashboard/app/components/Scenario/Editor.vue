<script setup lang="ts">
import type { ScenarioPlan, ScenarioVariant } from "~/utils/scenario";

const props = defineProps<{
  plan: ScenarioPlan;
  scopes?: { value: string; label: string }[];
}>();
const variants = defineModel<ScenarioVariant[]>({ required: true });
const { t } = useI18n();
const controls = computed(() =>
  props.plan.variables.flatMap(({ name, bounds }) =>
    bounds
      ? [{ value: name, label: name + " · " + bounds.min + " – " + bounds.max }]
      : [],
  ),
);
const addChange = (variant: ScenarioVariant) => {
  const variable =
    props.plan.variables.find(
      (v) => v.bounds && !variant.changes.some((c) => c.variable === v.name),
    ) ?? props.plan.variables.find((v) => v.bounds);
  if (!variable?.bounds) return;
  variant.changes.push({
    variable: variable.name,
    value: String(variable.bounds.min),
    at: "1",
    until: String(props.plan.horizon),
    condition: "",
    op: "ge",
    threshold: "0",
    node: "",
  });
};
const add = (source?: ScenarioVariant) => {
  const variant = {
    name: "",
    changes: source?.changes.map((change) => ({ ...change })) ?? [],
  };
  if (!source) addChange(variant);
  variants.value.push(variant);
};
</script>
<template>
  <div class="grid min-w-0 gap-4">
    <fieldset
      v-for="(variant, index) in variants"
      :key="index"
      class="grid min-w-0 gap-3 border-t border-layer-border pt-3"
    >
      <legend class="text-ui-meta">
        {{ t("scenario.arm", { n: index + 1 }) }}
      </legend>
      <UiInput
        v-model="variant.name"
        :label="t('scenario.name')"
        maxlength="63"
      />
      <div
        v-for="(change, i) in variant.changes"
        :key="i"
        class="grid min-w-0 items-end gap-2 bg-layer p-3 sm:grid-cols-2"
      >
        <UiSelect
          v-model="change.variable"
          :options="controls"
          :label="t('scenario.variable')"
        />
        <UiInput
          v-model="change.value"
          inputmode="decimal"
          :label="t('scenario.value')"
        />
        <UiInput
          v-model="change.at"
          inputmode="numeric"
          :label="t('scenario.at')"
        />
        <UiInput
          v-model="change.until"
          inputmode="numeric"
          :label="t('scenario.until')"
        />
        <UiSelect
          v-if="scopes && scopes.length > 1"
          v-model="change.node"
          :options="[{ value: '', label: t('scenario.all') }, ...scopes]"
          :label="t('scenario.scope')"
        />
        <UiSelect
          v-model="change.condition"
          :options="[
            { value: '', label: t('scenario.always') },
            ...plan.variables.map((v) => ({ value: v.name, label: v.name })),
          ]"
          :label="t('scenario.condition')"
        />
        <template v-if="change.condition">
          <UiSelect
            v-model="change.op"
            :options="[
              { value: 'ge', label: t('scenario.ge') },
              { value: 'le', label: t('scenario.le') },
            ]"
            :label="t('scenario.op')"
          />
          <UiInput
            v-model="change.threshold"
            inputmode="decimal"
            :label="t('scenario.threshold')"
          />
        </template>
        <UiButton
          variant="ghost"
          :disabled="variant.changes.length === 1"
          @click="variant.changes.splice(i, 1)"
          >{{ t("scenario.removeChange") }}</UiButton
        >
      </div>
      <div class="flex flex-wrap gap-2">
        <UiButton
          variant="secondary"
          :disabled="variant.changes.length >= 16"
          @click="addChange(variant)"
          >{{ t("scenario.addChange") }}</UiButton
        >
        <UiButton
          variant="ghost"
          :disabled="variants.length >= 8"
          @click="add(variant)"
          >{{ t("scenario.copy") }}</UiButton
        >
        <UiButton
          variant="ghost"
          :disabled="variants.length === 1"
          @click="variants.splice(index, 1)"
          >{{ t("scenario.remove") }}</UiButton
        >
      </div>
    </fieldset>
    <UiButton
      variant="secondary"
      :disabled="variants.length >= 8"
      @click="add()"
      >{{ t("scenario.add") }}</UiButton
    >
  </div>
</template>
