<script setup lang="ts">
import {
  parseDefinition,
  type Definition,
  type DashboardTemplate,
  type Widget,
} from "~/utils/analytics/index";
import {
  newSource,
  newWidget,
  blankBoard,
  instantiate,
} from "~/utils/boards/authoring";
const props = defineProps<{
  definition?: Definition;
  template?: DashboardTemplate;
  widget?: Widget;
  add?: boolean;
  busy: boolean;
  failed: boolean;
}>();
const emit = defineEmits<{ apply: [view: Definition]; close: [] }>();
const { t } = useI18n();
const draft = ref<Definition>(
  props.definition
    ? parseDefinition(JSON.stringify(props.definition))
    : props.template
      ? instantiate(props.template)
      : blankBoard(
          t("analytics.new"),
          t("analytics.source"),
          t("analytics.count"),
        ),
);
const tab = ref(props.widget || props.add ? "views" : "data");
const index = ref(0);
const selectedSource = computed(() => draft.value.sources[index.value]);
const selected = ref(props.widget?.id ?? draft.value.widgets[0]?.id);
const selectedWidget = computed(() =>
  draft.value.widgets.find((item) => item.id === selected.value),
);
const kinds: Widget["kind"][] = [
  "pivot",
  "chart",
  "graph",
  "map",
  "table",
  "metric",
  "slicer",
];
const modes: NonNullable<Widget["mode"]>[] = [
  "filter",
  "scope",
  "highlight",
  "independent",
];
const addWidget = () => {
  const item = newWidget(draft.value, t("analytics.widget"));
  draft.value.widgets.push(item);
  selected.value = item.id;
};
if (props.add) addWidget();
const addSource = () => {
  draft.value.sources.push(newSource(t("analytics.source")));
  index.value = draft.value.sources.length - 1;
  const source = draft.value.sources[index.value];
  if (source)
    draft.value.fields.push({
      id: "field_" + source.id,
      source: source.id,
      label: "",
      kind: "text",
    });
};
const removeSource = () => {
  const item = draft.value.sources.splice(index.value, 1)[0];
  draft.value.fields = draft.value.fields.filter(
    (field) => field.source !== item?.id,
  );
  index.value = 0;
};
const invalid = ref(false),
  json = ref("");
const switchTab = (value: string) => {
  try {
    if (tab.value === "code") {
      draft.value = parseDefinition(json.value);
      index.value = 0;
      selected.value = draft.value.widgets[0]?.id;
    }
    if (value === "code") json.value = JSON.stringify(draft.value, null, 2);
    tab.value = value;
    invalid.value = false;
  } catch {
    invalid.value = true;
  }
};
const submit = () => {
  try {
    const result = parseDefinition(
      tab.value === "code" ? json.value : draft.value,
    );
    if (result.state) throw new Error("IMPORT_STATE");
    invalid.value = false;
    emit("apply", result);
  } catch {
    invalid.value = true;
  }
};
</script>
<template>
  <UiDialog
    open
    presentation="tearsheet"
    :dismissible="!busy"
    :title="t('analytics.editor')"
    :close-label="t('ui.actions.close')"
    @close="emit('close')"
  >
    <div class="grid min-w-0 gap-4 p-4 md:p-6">
      <div class="flex flex-wrap gap-1">
        <UiButton
          v-for="key in ['data', 'model', 'views', 'code']"
          :key="key"
          :aria-pressed="tab === key"
          :variant="tab === key ? 'secondary' : 'ghost'"
          @click="switchTab(key)"
          >{{ t("analytics." + key) }}</UiButton
        >
      </div>
      <UiAlert v-if="invalid || failed" tone="danger">{{
        t(invalid ? "analytics.invalid" : "analytics.failed")
      }}</UiAlert>
      <template v-if="tab === 'data'">
        <div class="grid gap-3 md:grid-cols-2">
          <UiInput
            v-model="draft.title"
            :label="t('analytics.name')"
            required
          />
          <UiInput
            :model-value="draft.group ?? ''"
            :label="t('analytics.group')"
            :help="t('analytics.groupHelp')"
            @update:model-value="
              $event ? (draft.group = $event) : delete draft.group
            "
          />
        </div>
        <div class="flex flex-wrap items-end gap-2">
          <UiSelect
            v-model="index"
            :label="t('analytics.data')"
            :options="
              draft.sources.map((item, value) => ({
                value,
                label: item.label || item.id,
              }))
            "
          />
          <UiButton
            variant="secondary"
            :disabled="draft.sources.length >= 8"
            @click="addSource"
            >{{ t("analytics.addSource") }}</UiButton
          >
          <UiButton
            variant="ghost"
            :disabled="draft.sources.length === 1"
            @click="removeSource"
            >{{ t("analytics.removeSource") }}</UiButton
          >
        </div>
        <AnalyticsSource
          v-if="selectedSource"
          :key="selectedSource.id"
          v-model:fields="draft.fields"
          :model-value="selectedSource"
          @update:model-value="draft.sources[index] = $event"
        />
      </template>
      <AnalyticsSchema v-else-if="tab === 'model'" v-model="draft" />
      <template v-else-if="tab === 'views'">
        <div class="flex flex-wrap items-end gap-2">
          <UiSelect
            v-model="selected"
            :label="t('analytics.widget')"
            :options="
              draft.widgets.map((item) => ({
                value: item.id,
                label: item.title || item.id,
              }))
            "
          />
          <UiButton
            variant="secondary"
            :disabled="draft.widgets.length >= 24"
            @click="addWidget"
            >{{ t("analytics.addWidget") }}</UiButton
          >
        </div>
        <div
          v-if="selectedWidget"
          :key="selectedWidget.id"
          class="grid min-w-0 gap-4 md:grid-cols-3"
        >
          <UiInput
            v-model="selectedWidget.title"
            required
            :label="t('analytics.widgetTitle')"
          />
          <UiSelect
            v-model="selectedWidget.kind"
            :label="t('analytics.visualization')"
            :options="
              kinds.map((value) => ({ value, label: t('analytics.' + value) }))
            "
          />
          <UiInput
            v-model="selectedWidget.width"
            type="number"
            min="1"
            max="12"
            :label="t('analytics.width')"
          />
          <UiSelect
            v-model="selectedWidget.mode"
            :label="t('analytics.intent')"
            :placeholder="t('analytics.filter')"
            :options="
              modes.map((value) => ({ value, label: t('analytics.' + value) }))
            "
          />
          <UiInput
            :model-value="selectedWidget.group ?? ''"
            :label="t('analytics.group')"
            @update:model-value="
              $event
                ? (selectedWidget.group = $event)
                : delete selectedWidget.group
            "
          />
          <p class="text-sm text-muted">{{ t("analytics.axisHelp") }}</p>
          <AnalyticsAxisPicker
            v-model="selectedWidget.rows"
            :label="t('analytics.visual.rows')"
            :items="draft.fields"
          />
          <AnalyticsAxisPicker
            v-model="selectedWidget.columns"
            :label="t('analytics.visual.columns')"
            :items="draft.fields"
          />
          <AnalyticsAxisPicker
            v-model="selectedWidget.measures"
            :label="t('analytics.measures')"
            :items="draft.measures"
            :max="32"
          />
        </div>
      </template>
      <UiTextarea
        v-else
        v-model="json"
        rows="20"
        :label="t('analytics.code')"
        :help="t('analytics.codeHelp')"
      />
    </div>
    <template #footer>
      <UiButton variant="secondary" :disabled="busy" @click="emit('close')">{{
        t("actions.cancel")
      }}</UiButton>
      <UiButton :loading="busy" @click="submit">{{
        t("analytics.applyConfig")
      }}</UiButton>
    </template>
  </UiDialog>
</template>
