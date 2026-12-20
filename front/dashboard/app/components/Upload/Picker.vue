<script setup lang="ts">
const props = defineProps<{
  label: string;
  accept?: string;
  disabled?: boolean;
}>();
const emit = defineEmits<{ files: [files: File[]] }>();
const input = useTemplateRef<HTMLInputElement>("input");
const select = () => {
  const files = Array.from(input.value?.files ?? []);
  if (input.value) input.value.value = "";
  if (files.length && !props.disabled) emit("files", files);
};
defineExpose({ open: () => input.value?.click() });
</script>
<template>
  <input
    ref="input"
    type="file"
    multiple
    hidden
    :accept="accept"
    :disabled="disabled"
    :aria-label="label"
    @change="select"
  />
</template>
