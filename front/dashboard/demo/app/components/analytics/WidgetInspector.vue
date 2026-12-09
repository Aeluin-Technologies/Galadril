<script setup lang="ts">
import type { SelectOption } from "@galadril/ui/types";
import { widgetNames, type WidgetDefinition } from "./model";

const props = defineProps<{ widget: WidgetDefinition | undefined }>();
const open = defineModel<boolean>("open", { required: true });
const emit = defineEmits<{ apply: [widget: WidgetDefinition] }>();
const draft = ref<WidgetDefinition>();
watch(
  () => [props.widget, open.value] as const,
  ([widget, showing]) => {
    if (widget && showing) draft.value = { ...widget };
  },
  { immediate: true },
);

const sources: SelectOption<WidgetDefinition["source"]>[] = [
  { label: "Synthetic sales ledger", value: "sales-ledger" },
  { label: "Synthetic shipment register", value: "shipment-register" },
];
const dimensions: SelectOption<WidgetDefinition["dimension"]>[] = [
  { label: "Site", value: "site" },
  { label: "Product", value: "product" },
  { label: "Month", value: "month" },
];
const title = computed(() =>
  props.widget
    ? `Configure ${widgetNames[props.widget.kind]}`
    : "Configure widget",
);
const updateSource = (source: WidgetDefinition["source"] | undefined) => {
  if (!draft.value || !source) return;
  draft.value =
    source === "shipment-register"
      ? {
          ...draft.value,
          source,
          golRef: "logistics.Shipment",
          measure: "units",
        }
      : { ...draft.value, source, golRef: "commerce.Sale" };
};
const updateRef = (reference: WidgetDefinition["golRef"] | undefined) => {
  if (reference) {
    updateSource(
      reference === "logistics.Shipment" ? "shipment-register" : "sales-ledger",
    );
  }
};
const apply = () => {
  if (!draft.value || !draft.value.title.trim()) return;
  emit("apply", { ...draft.value, title: draft.value.title.trim() });
  open.value = false;
};
</script>

<template>
  <UiInspector v-model:open="open" :title="title">
    <form v-if="draft" class="grid gap-4 px-4 pb-6" @submit.prevent="apply">
      <UiInput v-model="draft.title" label="Widget title" required />
      <UiSelect
        :model-value="draft.source"
        label="Source"
        :options="sources"
        @update:model-value="updateSource"
      />
      <UiSelect
        v-model="draft.dimension"
        label="Dimension"
        :options="dimensions"
        :disabled="draft.kind === 'metric' || draft.kind === 'map'"
      />
      <UiSelect
        v-model="draft.measure"
        label="Measure"
        :options="[
          {
            label: 'Net revenue',
            value: 'revenue',
            disabled: draft.source === 'shipment-register',
          },
          { label: 'Units', value: 'units' },
        ]"
        :disabled="draft.kind === 'map'"
      />
      <UiSelect
        v-model="draft.aggregation"
        label="Aggregation"
        :options="[
          { label: 'Sum', value: 'sum' },
          { label: 'Average per observation', value: 'average' },
        ]"
        :disabled="draft.kind === 'map'"
      />
      <UiSelect
        :model-value="draft.golRef"
        label="GOL reference"
        :options="[
          { label: 'commerce.Sale', value: 'commerce.Sale' },
          { label: 'logistics.Shipment', value: 'logistics.Shipment' },
        ]"
        @update:model-value="updateRef"
      />
      <UiSelect
        v-model="draft.width"
        label="Widget width"
        :options="[
          { label: 'Half width', value: 'half' },
          { label: 'Full width', value: 'full' },
        ]"
      />
      <UiCheckbox
        v-model="draft.linkSelection"
        label="Share filters with the dashboard"
      />
      <p class="text-ui-meta text-muted">
        Linked widgets follow selections from the site map, product chart and
        shared analysis.
      </p>
      <UiButton type="submit" :disabled="!draft.title.trim()"
        >Apply configuration</UiButton
      >
    </form>
  </UiInspector>
</template>
