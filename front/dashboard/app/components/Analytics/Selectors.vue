<script setup lang="ts">
import type {
  AnalyticsFilter,
  Collection,
  Definition,
  Snapshot,
  SavedSelection,
} from "~/utils/analytics/index";
import { changeSelection, domain } from "~/utils/boards/context";

const props = defineProps<{
  definition: Definition;
  snapshot: Snapshot;
  collections: Collection[];
}>();
const filters = defineModel<AnalyticsFilter[]>({ required: true });
const intent = defineModel<string>("intent", { required: true });
const emit = defineEmits<{
  collect: [label: string, source: string, dynamic: boolean];
  restore: [collection: Collection, compare: boolean];
  remove: [id: string];
}>();
const { t } = useI18n();
const field = ref(""),
  selected = ref(""),
  needle = ref("");
const low = ref(""),
  high = ref(""),
  range = ref(false);
const saving = ref(false),
  name = ref(""),
  dynamic = ref(false);
const source = ref(props.definition.sources[0]?.id ?? "");
const dimension = computed(() =>
  props.definition.fields.find((item) => item.id === field.value),
);
const options = computed(() => [
  ...domain(props.definition, props.snapshot, field.value),
]);
const values = computed(() =>
  options.value
    .map((value, i) => ({
      label:
        value === null
          ? t("analytics.visual.missing")
          : String(value) || t("analytics.visual.blank"),
      value: String(i),
    }))
    .filter((item) =>
      item.label.toLowerCase().includes(needle.value.toLowerCase()),
    )
    .slice(0, 200),
);
const hasSelection = computed(() =>
  filters.value.some((item) => item.mode === "scope" || item.mode === "filter"),
);
watch(field, () => {
  selected.value = "";
  needle.value = "";
  range.value = false;
  low.value = "";
  high.value = "";
});
watch(
  () => props.snapshot,
  () => {
    selected.value = "";
    needle.value = "";
  },
);
watch(needle, () => {
  selected.value = "";
});
const apply = () => {
  const id = field.value,
    value = options.value[Number(selected.value)];
  if (!id || (!range.value && (!selected.value || value === undefined))) return;
  const query: AnalyticsFilter = { field: id };
  if (range.value) {
    if (low.value) query.min = low.value;
    if (high.value) query.max = high.value;
  } else if (value !== undefined) query.values = [value];
  const mode: SavedSelection["mode"] =
    intent.value === "highlight" ||
    intent.value === "scope" ||
    intent.value === "compare"
      ? intent.value
      : "filter";
  filters.value = changeSelection(filters.value, [query], "context", mode);
};
const summary = (item: AnalyticsFilter) => {
  const title =
    props.definition.fields.find((field) => field.id === item.field)?.label ??
    item.field;
  const label = item.indices
    ? t("analytics.visual.records", { n: item.indices.length })
    : item.values
      ? item.values
          .slice(0, 4)
          .map((value) =>
            value === null ? t("analytics.visual.missing") : String(value),
          )
          .join(", ") + (item.values.length > 4 ? " …" : "")
      : [item.min, item.max].join(" – ");
  return [t("analytics." + item.mode), title, label].join(" · ");
};
</script>
<template>
  <section
    class="grid min-w-0 gap-4 border-b border-layer-border bg-layer p-4"
    :aria-label="t('analytics.selectors')"
  >
    <div class="grid min-w-0 items-end gap-3 md:grid-cols-2 xl:grid-cols-4">
      <UiSelect
        v-model="intent"
        :label="t('analytics.intent')"
        :options="
          ['auto', 'filter', 'highlight', 'scope', 'compare'].map((value) => ({
            value,
            label: t('analytics.' + value),
          }))
        "
      />
      <UiSelect
        v-model="field"
        :label="t('analytics.field')"
        :placeholder="t('analytics.choose')"
        :options="
          definition.fields.map((item) => ({
            label: item.label,
            value: item.id,
          }))
        "
      />
      <div v-if="dimension" class="grid min-w-0 gap-2">
        <UiCheckbox
          v-if="['decimal', 'integer', 'timestamp'].includes(dimension.kind)"
          v-model="range"
          :label="t('analytics.range')"
        />
        <div v-if="range" class="grid grid-cols-2 gap-2">
          <UiInput v-model="low" :label="t('analytics.visual.from')" />
          <UiInput v-model="high" :label="t('analytics.visual.to')" />
        </div>
        <template v-else>
          <UiInput
            v-if="options.length > 200"
            v-model="needle"
            type="search"
            :label="t('analytics.search')"
            :help="t('analytics.limit')"
          />
          <UiSelect
            v-model="selected"
            :label="t('analytics.value')"
            :options="values"
            :placeholder="t('analytics.choose')"
          />
        </template>
      </div>
      <UiButton
        v-if="dimension"
        variant="secondary"
        :disabled="range ? !low && !high : !selected"
        @click="apply"
        >{{ t("analytics.apply") }}</UiButton
      >
    </div>
    <div class="flex flex-wrap items-center gap-2">
      <p
        role="status"
        class="text-sm text-muted"
        :aria-label="t('analytics.selectors')"
      >
        {{
          filters.length
            ? t("analytics.active", { n: filters.length })
            : t("analytics.all")
        }}
      </p>
      <UiButton
        v-for="(item, index) in filters"
        :key="index"
        size="sm"
        variant="ghost"
        :aria-label="t('analytics.clearOne', { label: summary(item) })"
        @click="filters = filters.filter((_, i) => i !== index)"
        >{{ summary(item) }} ×</UiButton
      >
      <UiButton
        v-if="filters.length"
        size="sm"
        variant="ghost"
        @click="filters = []"
        >{{ t("analytics.clear") }}</UiButton
      >
      <UiButton
        v-if="hasSelection"
        size="sm"
        variant="secondary"
        :disabled="collections.length >= 16"
        @click="saving = true"
        >{{ t("analytics.collect") }}</UiButton
      >
    </div>
    <div v-if="collections.length" class="flex flex-wrap gap-3">
      <div
        v-for="item in collections"
        :key="item.id"
        class="flex flex-wrap items-center gap-1"
      >
        <UiButton
          variant="ghost"
          size="sm"
          @click="emit('restore', item, false)"
          >{{ item.label }} ·
          {{ t(item.dynamic ? "analytics.dynamic" : "analytics.static") }} ·
          {{ item.indices.length }}</UiButton
        >
        <UiButton
          variant="secondary"
          size="sm"
          @click="emit('restore', item, true)"
          >{{ t("analytics.compare") }}</UiButton
        >
        <UiButton
          variant="ghost"
          size="sm"
          :aria-label="t('analytics.remove', { label: item.label })"
          @click="emit('remove', item.id)"
          >×</UiButton
        >
      </div>
    </div>
    <UiDialog
      v-model:open="saving"
      :title="t('analytics.collect')"
      :close-label="t('ui.actions.close')"
    >
      <div class="grid gap-3">
        <UiInput
          v-model="name"
          maxlength="120"
          :label="t('analytics.collection')"
        />
        <UiSelect
          v-model="source"
          :label="t('analytics.source')"
          :options="
            definition.sources.map((item) => ({
              value: item.id,
              label: item.label,
            }))
          "
        />
        <UiCheckbox
          v-model="dynamic"
          :label="t('analytics.dynamic')"
          :help="t('analytics.dynamicHelp')"
        />
      </div>
      <template #footer
        ><UiButton
          :disabled="!name.trim()"
          @click="
            emit('collect', name, source, dynamic);
            saving = false;
            name = '';
          "
          >{{ t("analytics.create") }}</UiButton
        ></template
      >
    </UiDialog>
  </section>
</template>
