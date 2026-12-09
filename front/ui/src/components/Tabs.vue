<script setup lang="ts">
import { onMounted, useId } from "vue";

const props = defineProps<{
  label: string;
  options: readonly { value: string; label: string; disabled?: boolean }[];
}>();
const model = defineModel<string>({ required: true });
const id = useId();

onMounted(async () => {
  // The tabs container reads each tab's value property during its first update.
  await import("@carbon/web-components/es/components/tabs/tab.js");
  await import("@carbon/web-components/es/components/tabs/tabs.js");
});

/** Carbon emits the selected tab as the event detail's item. */
const select = (event: Event) => {
  if (!(event instanceof CustomEvent)) return;
  const detail: unknown = event.detail;
  if (!detail || typeof detail !== "object" || !("item" in detail)) return;
  const item = detail.item;
  if (!(item instanceof HTMLElement)) return;
  const value = item.getAttribute("value");
  if (
    value !== null &&
    props.options.some((option) => option.value === value && !option.disabled)
  )
    model.value = value;
};
</script>

<template>
  <component
    :is="'cds-tabs'"
    :aria-label="label"
    :value.attr="model"
    @cds-tabs-selected="select"
  >
    <component
      :is="'cds-tab'"
      v-for="(option, index) in options"
      :id="`${id}-${index}`"
      :key="option.value"
      :value.attr="option.value"
      :selected.prop="option.value === model"
      :disabled.prop="option.disabled ?? false"
      >{{ option.label }}</component
    >
  </component>
</template>
