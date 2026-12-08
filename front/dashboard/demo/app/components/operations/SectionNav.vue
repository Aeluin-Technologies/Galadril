<script setup lang="ts">
const props = defineProps<{
  label: string;
  active: string;
  entries: readonly { label: string; id: string }[];
}>();
const route = useRoute();

const select = (value: string) => {
  if (props.entries.some(({ id }) => id === value))
    void navigateTo({ query: { ...route.query, view: value } });
};
</script>

<template>
  <UiTabs
    :label="label"
    :model-value="active"
    :options="entries.map(({ id, label }) => ({ value: id, label }))"
    @update:model-value="select"
  />
</template>
