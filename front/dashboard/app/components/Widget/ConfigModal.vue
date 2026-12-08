<script setup lang="ts">
import type { WidgetConfig, WidgetLayout } from "~/types/widget-layout";

const props = withDefaults(
  defineProps<{ isOpen?: boolean; widget?: WidgetLayout }>(),
  {
    widget: undefined,
  },
);
const emit = defineEmits<{ close: []; save: [widget: WidgetLayout] }>();
const formData = ref<WidgetConfig>({});
const formId = useId();

watch(
  () => props.widget,
  (newWidget) => {
    if (newWidget) formData.value = { ...newWidget.config };
  },
  { immediate: true },
);

const handleSave = () => {
  if (!props.widget) return;
  emit("save", { ...props.widget, config: formData.value });
  emit("close");
};
</script>

<template>
  <UiDialog
    :open="isOpen"
    :title="
      $t('builder.config_modal.title', { type: widget?.type || 'Widget' })
    "
    @close="emit('close')"
  >
    <form :id="formId" @submit.prevent="handleSave">
      <div v-if="widget?.type === 'Card'" class="space-y-4">
        <UiInput
          v-model="formData.title"
          :label="$t('builder.config_modal.card.title')"
          autofocus
        />
        <UiInput
          v-model="formData.value"
          :label="$t('builder.config_modal.card.value')"
        />
        <UiInput
          v-model="formData.trend"
          :label="$t('builder.config_modal.card.trend')"
        />
      </div>

      <UiInput
        v-else-if="
          widget?.type === 'LineChart' ||
          widget?.type === 'Alerts' ||
          widget?.type === 'Objects'
        "
        v-model="formData.title"
        :label="$t('builder.config_modal.generic.title')"
        :help="
          widget.type === 'LineChart'
            ? $t('builder.config_modal.line_chart.info')
            : undefined
        "
        autofocus
      />

      <p v-else-if="widget?.type === 'Map'" class="text-ui text-muted">
        {{ $t("builder.config_modal.map.info") }}
      </p>
    </form>

    <template #footer>
      <UiButton
        variant="secondary"
        type="button"
        :autofocus="widget?.type === 'Map'"
        @click="emit('close')"
      >
        {{ $t("builder.config_modal.buttons.cancel") }}
      </UiButton>
      <UiButton variant="primary" type="submit" :form="formId">
        {{ $t("builder.config_modal.buttons.save") }}
      </UiButton>
    </template>
  </UiDialog>
</template>
