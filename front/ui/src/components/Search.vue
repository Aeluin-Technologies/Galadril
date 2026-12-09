<script setup lang="ts">
import { onMounted } from "vue";

defineProps<{ label: string; placeholder?: string }>();
const value = defineModel<string>({ default: "" });

onMounted(
  () => import("@carbon/web-components/es/components/search/search.js"),
);

const update = (event: Event) => {
  if (!(event instanceof CustomEvent)) return;
  const detail: unknown = event.detail;
  if (
    detail &&
    typeof detail === "object" &&
    "value" in detail &&
    typeof detail.value === "string"
  )
    value.value = detail.value;
};
</script>

<template>
  <component
    :is="'cds-search'"
    :label-text="label"
    :placeholder="placeholder"
    :value="value"
    type="search"
    size="md"
    @cds-search-input="update"
  />
</template>
