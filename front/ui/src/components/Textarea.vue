<script setup lang="ts">
import { nextTick, onMounted, ref, useAttrs, watch } from "vue";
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
    autosize?: boolean;
    variant?: "field" | "composer";
  }>(),
  { variant: "field" },
);
const model = defineModel<string>();
const attrs = useAttrs();
const ariaInvalid = () =>
  attrs["aria-invalid"] === true || attrs["aria-invalid"] === "true";
const input = ref<HTMLTextAreaElement | null>(null);
const resize = async () => {
  await nextTick();
  if (!props.autosize || !input.value) return;
  input.value.style.height = "auto";
  input.value.style.height = `${Math.min(input.value.scrollHeight, 220)}px`;
};

watch(model, resize);
onMounted(resize);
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
    <textarea
      ref="input"
      v-bind="$attrs"
      :id="field.id"
      v-model="model"
      data-ui="textarea"
      :required="required"
      :disabled="disabled"
      :aria-invalid="field.invalid || ariaInvalid()"
      :aria-describedby="
        [field.describedby, attrs['aria-describedby']]
          .filter((description) => typeof description === 'string')
          .join(' ') || undefined
      "
      class="cds--text-area ui-text-area"
      :class="{ 'ui-text-area--composer': variant === 'composer' }"
    />
  </Field>
</template>
