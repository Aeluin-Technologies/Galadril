<script setup lang="ts" generic="T extends string | number = string">
import { computed, ref, useAttrs } from "vue";
import Field from "./Field.vue";

defineOptions({ inheritAttrs: false });
const props = withDefaults(
  defineProps<{
    id?: string;
    label?: string;
    help?: string;
    error?: string;
    required?: boolean;
    disabled?: boolean;
    type?: string;
    value?: T;
  }>(),
  { type: "text" },
);
const model = defineModel<T>();
const attrs = useAttrs();
const ariaInvalid = () =>
  attrs["aria-invalid"] === true || attrs["aria-invalid"] === "true";
const describedBy = () =>
  typeof attrs["aria-describedby"] === "string"
    ? attrs["aria-describedby"]
    : undefined;
const bound = computed({
  get: () => model.value ?? props.value,
  set: (value: T | undefined) => {
    model.value = value;
  },
});
const input = ref<HTMLInputElement | null>(null);
defineExpose({
  focus: () => input.value?.focus(),
  select: () => input.value?.select(),
});
</script>

<template>
  <Field
    :id="id"
    :label="label"
    :help="help"
    :error="error"
    :required="required"
    v-slot="field"
  >
    <input
      ref="input"
      v-bind="$attrs"
      :id="field.id"
      v-model="bound"
      data-ui="input"
      :type="type"
      :required="required"
      :disabled="disabled"
      :aria-invalid="field.invalid || ariaInvalid()"
      :data-invalid="field.invalid || ariaInvalid() ? '' : undefined"
      :aria-describedby="
        [field.describedby, describedBy()].filter(Boolean).join(' ') ||
        undefined
      "
      class="cds--text-input ui-text-input"
    />
  </Field>
</template>
