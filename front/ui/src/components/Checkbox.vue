<script setup lang="ts" generic="T extends boolean | string[] = boolean">
import { computed, useId } from "vue";

defineOptions({ inheritAttrs: false });
const props = defineProps<{
  id?: string;
  label?: string;
  help?: string;
  disabled?: boolean;
  checked?: T;
}>();
const model = defineModel<T>();
const bound = computed({
  get: () => model.value ?? props.checked,
  set: (value: T | undefined) => {
    model.value = value;
  },
});
const generated = useId();
const id = computed(() => props.id ?? generated);
</script>

<template>
  <component
    :is="label ? 'div' : 'span'"
    data-ui="checkbox"
    class="ui-checkbox relative inline-flex flex-col"
  >
    <input
      v-bind="$attrs"
      :id="id"
      v-model="bound"
      type="checkbox"
      :disabled="disabled"
      :aria-describedby="help ? `${id}-help` : undefined"
      class="cds--checkbox ui-checkbox-input"
    />
    <component
      :is="label ? 'label' : 'span'"
      :for="label ? id : undefined"
      :aria-hidden="label ? undefined : true"
      class="cds--checkbox-label"
    >
      <span v-if="label" class="cds--checkbox-label-text">{{ label }}</span>
    </component>
    <p
      v-if="help"
      :id="`${id}-help`"
      class="mt-1 ps-[1.875rem] text-ui-meta text-muted"
    >
      {{ help }}
    </p>
  </component>
</template>

<style>
.ui-checkbox > .ui-checkbox-input {
  /* Keep the native control as the pointer and keyboard target for either label mode. */
  z-index: 1;
  inline-size: 1rem;
  block-size: 1rem;
  inset-block-start: 3px;
  inset-inline-start: 3px;
  margin: 0;
  clip: auto;
  opacity: 0;
}

.ui-checkbox > .ui-checkbox-input:not(:disabled) {
  cursor: pointer;
}
</style>
