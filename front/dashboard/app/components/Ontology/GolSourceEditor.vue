<script setup lang="ts">
defineProps<{ label: string; disabled?: boolean }>();

const source = defineModel<string>({ required: true });
const container = useTemplateRef<HTMLElement>("container");

/** Focus the source or select the range associated with a diagnostic. */
const focus = (range?: { start: number; end: number }) => {
  const input = container.value?.querySelector("textarea");
  input?.focus();
  if (range) input?.setSelectionRange(range.start, range.end);
};

defineExpose({ focus });
</script>

<template>
  <div ref="container">
    <UiTextarea
      v-model="source"
      :label="label"
      :disabled="disabled"
      class="min-h-[55vh] font-mono text-ui"
      spellcheck="false"
    />
  </div>
</template>
