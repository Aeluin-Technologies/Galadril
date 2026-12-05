<script setup lang="ts">
import type { Json } from "~/utils/pipeline";

const props = defineProps<{
  /** Captured when entering metadata mode so editing a key preserves row identity. */
  initialConditions?: Json;
}>();
const emit = defineEmits<{
  /** Expected values keyed by nonempty metadata paths in the Registry draft. */
  change: [conditions: Record<string, string>];
}>();

const initial = props.initialConditions;
const rows = ref(
  initial && typeof initial === "object" && !Array.isArray(initial)
    ? Object.entries(initial).map(([key, value]) => ({
        id: crypto.randomUUID(),
        key,
        value: String(value ?? ""),
      }))
    : [],
);

const publish = () => {
  emit(
    "change",
    Object.fromEntries(
      rows.value.filter((row) => row.key).map((row) => [row.key, row.value]),
    ),
  );
};

const addCondition = () => {
  rows.value.push({
    id: crypto.randomUUID(),
    key: "record.metadata.title",
    value: "",
  });
  publish();
};

const remove = (id: string) => {
  rows.value = rows.value.filter((row) => row.id !== id);
  publish();
};
</script>
<template>
  <div
    v-for="row in rows"
    :key="row.id"
    class="grid gap-3 rounded border border-border p-3"
  >
    <UiInput
      v-model="row.key"
      :label="$t('pipeline.composition.metadata_key')"
      @update:model-value="publish"
    />
    <UiInput
      v-model="row.value"
      :label="$t('pipeline.composition.expected_value')"
      @update:model-value="publish"
    />
    <UiButton variant="ghost" @click="remove(row.id)">{{
      $t("ui.actions.delete")
    }}</UiButton>
  </div>
  <UiButton
    variant="secondary"
    :disabled="rows.length >= 16"
    @click="addCondition"
    >{{ $t("pipeline.composition.add_condition") }}</UiButton
  >
</template>
