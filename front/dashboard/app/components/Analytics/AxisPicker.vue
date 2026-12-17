<script setup lang="ts">
const props = defineProps<{
  label: string;
  items: { id: string; label: string }[];
  max?: number;
}>();
const selected = defineModel<string[]>({ required: true });
const choices = computed(() =>
  props.items
    .filter((item) => !selected.value.includes(item.id))
    .map((item) => ({ value: item.id, label: item.label || item.id })),
);
</script>
<template>
  <div class="grid min-w-0 content-start gap-1">
    <UiSelect
      :label="label"
      :model-value="''"
      :disabled="!choices.length || selected.length >= (max ?? 8)"
      :placeholder="$t('analytics.choose')"
      :options="choices"
      @update:model-value="$event && (selected = [...selected, $event])"
    />
    <UiButton
      v-for="(id, i) in selected"
      :key="id"
      variant="ghost"
      size="sm"
      align="start"
      @click="selected = selected.filter((key) => key !== id)"
      >{{ i + 1 }} ·
      {{ items.find((item) => item.id === id)?.label || id }} ×</UiButton
    >
  </div>
</template>
