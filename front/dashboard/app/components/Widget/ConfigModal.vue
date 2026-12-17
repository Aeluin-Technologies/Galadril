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

/** The adapter owns initial field focus. A second deferred Carbon focus can
 * run after Escape and steal focus back from the launcher. */
const fieldFocus = computed(() =>
  props.widget && props.widget.type !== "Map" ? "" : undefined,
);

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
  <UiCarbonModal
    :open="isOpen"
    :managed-focus="fieldFocus"
    :title="
      $t('builder.config_modal.title', { type: widget?.type || 'Widget' })
    "
    :confirm-label="$t('builder.config_modal.buttons.save')"
    :cancel-label="$t('builder.config_modal.buttons.cancel')"
    @update:open="emit('close')"
    @submit="handleSave"
  >
    <div v-if="widget?.type === 'Card'" class="space-y-4">
      <UiInput
        v-model="formData.title"
        :label="$t('builder.config_modal.card.title')"
        data-modal-primary-focus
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

    <div v-else-if="widget?.type === 'Inference'" class="space-y-4">
      <UiInput
        v-model="formData.pipelineId"
        :label="$t('pipeline.partition.pipelineId')"
        data-modal-primary-focus
      />
      <UiInput
        v-model="formData.stepId"
        :label="$t('pipeline.partition.stepId')"
      />
      <UiInput
        v-model="formData.runId"
        :label="$t('pipeline.partition.runId')"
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
      data-modal-primary-focus
    />

    <p v-else-if="widget?.type === 'Map'" class="text-ui text-muted">
      {{ $t("builder.config_modal.map.info") }}
    </p>
  </UiCarbonModal>
</template>
