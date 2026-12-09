<script setup lang="ts">
defineProps<{
  label: string;
  prompt?: string;
  shortcut?: string;
  open?: boolean;
}>();
const emit = defineEmits<{ click: [event: MouseEvent] }>();
</script>

<template>
  <button
    type="button"
    data-ui="search-trigger"
    :aria-label="label"
    aria-haspopup="dialog"
    :aria-expanded="open"
    class="ui-search-trigger"
    @click="emit('click', $event)"
  >
    <span class="ui-search-icon" aria-hidden="true" />
    <span class="ui-search-trigger__prompt">{{ prompt ?? label }}</span>
    <kbd
      v-if="shortcut"
      aria-hidden="true"
      class="ui-search-trigger__shortcut"
      >{{ shortcut }}</kbd
    >
  </button>
</template>
