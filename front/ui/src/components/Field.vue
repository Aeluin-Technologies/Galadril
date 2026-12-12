<script setup lang="ts">
import { computed, useId } from "vue";

const props = defineProps<{
  id?: string;
  label?: string;
  help?: string;
  error?: string;
  required?: boolean;
}>();
const generated = useId();
const fieldId = computed(() => props.id ?? generated);
const description = computed(() =>
  props.error
    ? `${fieldId.value}-error`
    : props.help
      ? `${fieldId.value}-help`
      : undefined,
);
</script>

<template>
  <div v-if="label || help || error" data-ui="field" class="cds--form-item">
    <label v-if="label" :for="fieldId" class="cds--label"
      >{{ label
      }}<span v-if="required" aria-hidden="true" class="ui-field-required"
        >*</span
      ></label
    >
    <slot :id="fieldId" :describedby="description" :invalid="Boolean(error)" />
    <p
      v-if="error"
      :id="`${fieldId}-error`"
      class="cds--form-requirement ui-field-error"
    >
      {{ error }}
    </p>
    <p v-else-if="help" :id="`${fieldId}-help`" class="cds--form__helper-text">
      {{ help }}
    </p>
  </div>
  <slot
    v-else
    :id="fieldId"
    :describedby="description"
    :invalid="Boolean(error)"
  />
</template>
