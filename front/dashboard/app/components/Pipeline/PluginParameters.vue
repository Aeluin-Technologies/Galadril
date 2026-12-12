<script setup lang="ts">
import {
  parameterFields,
  parseParameters,
  sourceConfig,
  sourceParameters,
} from "~/utils/plugin-blocks";
import type { PluginBlock } from "~/utils/plugin-blocks";
import type { Json, NodeConfig } from "~/utils/pipeline";
import type { ExtensionEntry, ExtensionValues } from "~/utils/extension-ui";
import {
  editorValues,
  parameterEditors,
  privateParameterKeys,
} from "./extension-parameters.ts";
const { t, te } = useI18n();
const props = defineProps<{ capability: PluginBlock }>();
const { releases } = useNuxtApp().$extensionUi;
const release = computed(() =>
  releases.value.find(
    (item) =>
      item.capabilityId === props.capability.id &&
      item.version === props.capability.pluginVersion,
  ),
);
const config = defineModel<NodeConfig>({ required: true });
const emit = defineEmits<{ valid: [value: boolean] }>();
const fields = computed(() => parameterFields(props.capability));
const schema = computed(() =>
  parseParameters(props.capability.parametersSchemaJson),
);
const editors = computed(() => parameterEditors(release.value, schema.value));
const editedKeys = computed(
  () =>
    new Set(editors.value.flatMap((entry) => entry.fields.map(({ id }) => id))),
);
const protectedKeys = shallowRef(new Set<string>());
const revoked = ref(false);
const values = computed(() =>
  props.capability.stepType === "source"
    ? sourceParameters(config.value)
    : (config.value.params ?? {}),
);
const withoutProtected = (source: Record<string, Json>): Record<string, Json> =>
  Object.fromEntries(
    Object.entries(source).filter(([id]) => !protectedKeys.value.has(id)),
  );
const text = ref("");
const failed = ref(false);
const advanced = ref(false);
const models = ref<Array<{ value: string; label: string }>>([]);
const modelFailed = ref(false);
const catalog = usePipelineCatalog();
let generation = 0;
async function loadModels() {
  const own = ++generation;
  try {
    const result = await catalog.models();
    if (own === generation)
      models.value = result.map((item) => ({
        value: item.alias,
        label: item.alias,
      }));
  } catch {
    if (own === generation) modelFailed.value = true;
  }
}
onMounted(() => {
  if (fields.value.some((field) => field.format === "model-alias"))
    void loadModels();
});
onBeforeUnmount(() => {
  generation++;
  catalog.cancel();
});
const schemas = [
  "audio",
  "document",
  "image",
  "observation_context",
  "sensor",
  "text",
  "transaction",
  "video",
];
const schemaOptions = computed(() => {
  const builtins = schemas.map((name) => ({
    value: `schemas/avro/${name}.avsc`,
    label: t(`pipeline.schemas.${name}`),
  }));
  const declared = fields.value.find(
    (field) => field.key === "schema_path",
  )?.options;
  const options = declared
    ? declared.map((value) => ({
        value,
        label:
          builtins.find((option) => option.value === value)?.label ?? value,
      }))
    : builtins;
  const stored = values.value.schema_path;
  if (typeof stored !== "string" || !stored) return options;
  const name = declared
    ? undefined
    : schemas.find((item) => stored === `${item}.avsc`);
  if (name)
    return options.map((item) =>
      item.value.endsWith(`/${name}.avsc`) ? { ...item, value: stored } : item,
    );
  return options.some((item) => item.value === stored)
    ? options
    : [
        ...options,
        { value: stored, label: t("pipeline.schemas.custom"), disabled: true },
      ];
});
function label(field: (typeof fields.value)[number]): string {
  const key = `pipeline.review.fields.${field.key}`;
  if (
    field.label !== field.key &&
    !["topic", "match_pattern", "schema_path", "action"].includes(field.key)
  )
    return field.label;
  if (te(key)) return t(key);
  return field.label === field.key
    ? field.key
        .replaceAll("_", " ")
        .replace(/^./, (first) => first.toUpperCase())
    : field.label;
}
function help(field: (typeof fields.value)[number]): string | undefined {
  const key = `pipeline.fieldHelp.${field.key}`;
  return te(key) ? t(key) : field.help;
}
const visibleFields = computed(() =>
  fields.value.filter(
    (field) =>
      !editedKeys.value.has(field.key) &&
      !protectedKeys.value.has(field.key) &&
      (advanced.value ||
        (!field.advanced &&
          !(props.capability.kind === "MODEL" && field.key === "action"))) &&
      (field.key !== "cron" || values.value.trigger === "cron") &&
      (!field.visibleWhen ||
        values.value[field.visibleWhen.parameter] === field.visibleWhen.equals),
  ),
);
function publish(value: Record<string, Json>) {
  if (
    revoked.value ||
    Object.keys(value).some((key) => protectedKeys.value.has(key))
  ) {
    failed.value = true;
    emit("valid", false);
    return;
  }
  config.value =
    props.capability.stepType === "source"
      ? sourceConfig(config.value, value, schema.value)
      : { ...config.value, params: value };
  const complete = fields.value.every(
    (field) =>
      !field.required ||
      (value[field.key] !== undefined && value[field.key] !== ""),
  );
  emit("valid", !failed.value && complete);
}
const updateEditor = (entry: ExtensionEntry, edited: ExtensionValues) => {
  if (!release.value || !editors.value.includes(entry)) return;
  const projected = editorValues(entry, edited, schema.value);
  if (Object.keys(projected).length !== Object.keys(edited).length) {
    failed.value = true;
    emit("valid", false);
    return;
  }
  const keys = new Set(entry.fields.map(({ id }) => id));
  const next = {
    ...Object.fromEntries(
      Object.entries(values.value).filter(([key]) => !keys.has(key)),
    ),
    ...projected,
  };
  failed.value = false;
  publish(next);
  text.value = JSON.stringify(withoutProtected(next), null, 2);
};
function update(
  key: string,
  type: string,
  value: string | number | boolean | undefined,
) {
  const field = fields.value.find((field) => field.key === key);
  if (value === "" && !field?.required) {
    const next = Object.fromEntries(
      Object.entries(values.value).filter(([name]) => name !== key),
    );
    failed.value = false;
    publish(next);
    text.value = JSON.stringify(withoutProtected(next), null, 2);
    return;
  }
  const parsed =
    type === "integer" || type === "number" ? Number(value) : (value ?? "");
  if (
    (type === "integer" || type === "number") &&
    (value === "" ||
      !Number.isFinite(parsed) ||
      (type === "integer" && !Number.isInteger(parsed)))
  ) {
    failed.value = true;
    emit("valid", false);
    return;
  }
  failed.value = false;
  const next = { ...values.value, [key]: parsed };
  publish(next);
  text.value = JSON.stringify(withoutProtected(next), null, 2);
}
function edit(value: string | undefined) {
  text.value = value ?? "";
  try {
    const next = parseParameters(text.value);
    if (Object.keys(next).some((key) => protectedKeys.value.has(key))) {
      text.value = JSON.stringify(withoutProtected(next), null, 2);
      failed.value = true;
      emit("valid", false);
      return;
    }
    failed.value = false;
    publish(next);
  } catch {
    failed.value = true;
    emit("valid", false);
  }
}
watch(
  [() => release.value?.revision, schema],
  ([revision, parameters], [previous]) => {
    protectedKeys.value = new Set([
      ...protectedKeys.value,
      ...privateParameterKeys(release.value, parameters),
    ]);
    if (previous && !revision) revoked.value = true;
    if (revision) revoked.value = false;
    text.value = JSON.stringify(withoutProtected(values.value), null, 2);
    if (revoked.value) emit("valid", false);
  },
  { immediate: true, flush: "sync" },
);
onMounted(() => publish(values.value));
</script>
<template>
  <div class="ui-plugin-parameters">
    <p class="ui-settings-note">{{ capability.description }}</p>
    <template v-if="release">
      <ExtensionDeclarative
        v-for="entry in editors"
        :key="`${release.revision}/${entry.id}`"
        :release="release"
        :entry="entry"
        :model-value="editorValues(entry, values, schema)"
        @update:model-value="updateEditor(entry, $event)"
      />
    </template>
    <template v-for="field in visibleFields" :key="field.key">
      <UiSelect
        v-if="field.key === 'schema_path' && capability.stepType === 'source'"
        :label="label(field)"
        :help="help(field)"
        :model-value="String(values[field.key] ?? '')"
        :options="schemaOptions"
        @update:model-value="update(field.key, field.type, $event)"
      />
      <UiCheckbox
        v-else-if="field.type === 'boolean'"
        :label="label(field)"
        :model-value="values[field.key] === true"
        @update:model-value="update(field.key, field.type, $event)"
      />
      <UiSelect
        v-else-if="field.options"
        :label="label(field)"
        :model-value="String(values[field.key] ?? '')"
        :options="field.options.map((value) => ({ value, label: value }))"
        @update:model-value="update(field.key, field.type, $event)"
      />
      <UiSelect
        v-else-if="field.format === 'model-alias'"
        :label="label(field)"
        :help="help(field)"
        :model-value="String(values[field.key] ?? '')"
        :options="models"
        @update:model-value="update(field.key, field.type, $event)"
      />
      <PipelineResourceField
        v-else-if="field.format === 'resource-select-v1' && release"
        :key="
          JSON.stringify([
            capability.id,
            capability.pluginVersion,
            release.revision,
            field.key,
          ])
        "
        :revision="release.revision"
        :label="label(field)"
        :help="help(field)"
        :capability="capability"
        :model-value="String(values[field.key] ?? '')"
        @update:model-value="update(field.key, field.type, $event)"
      />
      <UiAlert
        v-else-if="field.format === 'resource-select-v1'"
        tone="danger"
        >{{ $t("pipeline.plugins.resourcesError") }}</UiAlert
      >
      <UiTextarea
        v-else-if="field.format === 'multiline'"
        :label="label(field)"
        :help="help(field)"
        :model-value="String(values[field.key] ?? '')"
        rows="5"
        @update:model-value="update(field.key, field.type, $event)"
      />
      <UiInput
        v-else
        :label="label(field)"
        :required="field.required"
        :help="help(field)"
        :min="field.minimum"
        :max="field.maximum"
        :type="
          field.type === 'integer' || field.type === 'number'
            ? 'number'
            : 'text'
        "
        :model-value="String(values[field.key] ?? '')"
        @update:model-value="update(field.key, field.type, $event)"
      />
    </template>
    <UiButton
      v-if="capability.id !== 'core.input.kafka'"
      variant="ghost"
      @click="advanced = !advanced"
      >{{ $t("pipeline.plugins.advanced") }}</UiButton
    >
    <UiTextarea
      v-if="advanced"
      :label="$t('pipeline.plugins.parameters')"
      :model-value="text"
      rows="8"
      @update:model-value="edit"
    />
    <UiAlert v-if="modelFailed" tone="danger">{{
      $t("pipeline.composition.models_unavailable")
    }}</UiAlert>
    <UiAlert v-if="revoked" tone="danger">{{
      $t("pipeline.plugins.unavailable")
    }}</UiAlert>
    <UiAlert v-if="failed" tone="danger">{{
      $t("pipeline.plugins.invalid")
    }}</UiAlert>
  </div>
</template>
