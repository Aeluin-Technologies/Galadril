<script setup lang="ts">
defineProps<{ label: string; total: number; size: number; index: number }>();
const emit = defineEmits<{ page: [index: number] }>();
const { t } = useI18n();
</script>

<template>
  <div
    v-if="total > size"
    class="flex flex-wrap items-center gap-2"
    role="group"
    :aria-label="label"
  >
    <UiButton
      variant="ghost"
      size="sm"
      :disabled="index === 0"
      @click="emit('page', index - 1)"
      >{{ t("analytics.visual.previous") }}</UiButton
    >
    <span class="text-ui-meta text-muted tabular-nums" aria-live="polite"
      >{{ label }} ·
      {{
        t("analytics.visual.page", {
          first: index * size + 1,
          last: Math.min((index + 1) * size, total),
          total,
        })
      }}</span
    >
    <UiButton
      variant="ghost"
      size="sm"
      :disabled="(index + 1) * size >= total"
      @click="emit('page', index + 1)"
      >{{ t("analytics.visual.next") }}</UiButton
    >
  </div>
</template>
