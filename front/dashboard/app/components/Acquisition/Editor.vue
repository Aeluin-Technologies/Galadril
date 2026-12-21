<script setup lang="ts">
import {
  destinationKey,
  saveDraft,
  sourceControls,
  type AcquisitionView,
  type Change,
  type Draft,
  type Source,
} from "~/utils/acquisition";

const props = defineProps<{
  view: AcquisitionView;
  source?: Source;
  busy: boolean;
  error: string;
}>();
const emit = defineEmits<{ save: [change: Change] }>();
const { t } = useI18n();
const initial = props.source?.spec;
const draft = reactive<Draft>({
  id: props.source?.id ?? "",
  connector: initial?.connector ?? "",
  connection: initial?.connection ?? "",
  selection: initial?.selection ?? "",
  destination: initial ? destinationKey(initial) : "",
  mediaType: initial?.mediaType ?? "",
  intervalSeconds: initial?.intervalSeconds ?? 300,
  retentionDays: initial?.retentionDays ?? 30,
  fileName: initial?.fileName ?? "",
});
const connectors = computed(() =>
  props.view.catalog
    .map((item) => ({
      label: item.title + " · " + item.id,
      value: item.id,
      group: t(item.authorized ? "sources.available" : "sources.catalog"),
    }))
    .sort((a, b) => a.label.localeCompare(b.label)),
);
const chooseConnector = (value: string | string[]) => {
  if (typeof value === "string") draft.connector = value;
};
const selected = computed(() =>
  props.view.catalog.find((item) => item.id === draft.connector),
);
const approved = computed(
  () => selected.value?.installed && selected.value.authorized,
);
const controls = computed(() => sourceControls(props.view, draft));
const connection = computed(() => controls.value.connection);
watch(
  () => draft.connector,
  () => {
    draft.connection = "";
  },
);
watch(
  () => draft.connection,
  () => {
    if (connection.value) {
      draft.intervalSeconds = Math.max(
        300,
        connection.value.minIntervalSeconds,
      );
      draft.retentionDays = Math.min(30, connection.value.retentionDays);
    }
    draft.selection = "";
    draft.destination = "";
  },
);
watch(
  () => draft.destination,
  () => {
    draft.mediaType = "";
  },
);
const change = computed(() => saveDraft(props.view, draft, props.source));
const duplicate = computed(
  () => !props.source && props.view.items.some((item) => item.id === draft.id),
);
const submit = () => {
  if (change.value && !props.busy) emit("save", change.value);
};
</script>
<template>
  <form class="space-y-6" :aria-busy="busy" @submit.prevent="submit">
    <fieldset class="grid min-w-0 gap-4 sm:grid-cols-2" :disabled="busy">
      <legend class="mb-3 text-ui-section">{{ t("sources.catalog") }}</legend>
      <UiSearchSelect
        :model-value="draft.connector"
        :options="connectors"
        :label="t('sources.connector')"
        :search-label="t('sources.search')"
        :empty-label="t('sources.noMatches')"
        :disabled="busy || !connectors.length"
        @update:model-value="chooseConnector"
      />
      <p v-if="!connectors.length" class="sm:col-span-2">
        {{ t("sources.noMatches") }}
      </p>
      <div v-if="selected" class="space-y-2 break-words text-ui sm:col-span-2">
        <p>{{ selected.description }}</p>
        <p class="text-muted">
          {{ t("sources.version", { version: selected.version }) }} ·
          {{ t(selected.installed ? "sources.installed" : "sources.missing") }}
          ·
          {{
            t(selected.qualified ? "sources.qualified" : "sources.unqualified")
          }}
        </p>
        <p>
          {{
            t("sources.runtime", {
              jvm: t(selected.jvm ? "sources.yes" : "sources.no"),
              native: t(selected.native ? "sources.yes" : "sources.no"),
            })
          }}
        </p>
        <details v-if="selected.parameters.length">
          <summary class="cursor-pointer text-accent">
            {{ t("sources.parameters") }}
          </summary>
          <ul class="mt-2 text-muted">
            <li v-for="parameter in selected.parameters" :key="parameter.name">
              <span class="font-mono">{{ parameter.name }}</span> ·
              {{ parameter.kind }} ·
              {{
                t(parameter.required ? "sources.required" : "sources.optional")
              }}
            </li>
          </ul>
        </details>
        <UiAlert
          v-if="!approved || !selected.connections.length"
          tone="warning"
          >{{ t("sources.unavailable") }}</UiAlert
        >
      </div>
    </fieldset>
    <template v-if="approved && selected?.connections.length">
      <fieldset class="grid min-w-0 gap-4 sm:grid-cols-2" :disabled="busy">
        <legend class="mb-3 text-ui-section">{{ t("sources.binding") }}</legend>
        <UiSelect
          v-for="field in controls.selects"
          :key="field.key"
          v-model="draft[field.key]"
          :options="field.options"
          :label="t(`sources.${field.label}`)"
          :placeholder="t('sources.choose')"
          :disabled="busy || !field.options.length"
          required
        />
        <p v-if="connection" class="break-all text-ui text-muted sm:col-span-2">
          {{
            t("sources.scope", {
              group: connection.group,
              classification: t(`sources.classes.${connection.classification}`),
            })
          }}
        </p>
        <UiAlert
          v-if="controls.missingDestination"
          tone="warning"
          class="sm:col-span-2"
          >{{ t("sources.noDestination") }}</UiAlert
        >
        <p
          v-if="controls.destination"
          class="break-all font-mono text-ui text-muted sm:col-span-2"
        >
          {{ t("sources.pin", controls.destination) }}
        </p>
      </fieldset>
      <fieldset
        v-if="connection"
        class="grid min-w-0 gap-4 sm:grid-cols-2"
        :disabled="busy"
      >
        <legend class="mb-3 text-ui-section">
          {{ t("sources.settings") }}
        </legend>
        <UiInput
          v-model="draft.id"
          :label="t('sources.id')"
          :help="t('sources.slug')"
          :error="duplicate ? t('sources.duplicate') : undefined"
          :disabled="!!source"
          pattern="[a-z][a-z0-9_\-]{0,62}"
          maxlength="63"
          required
        />
        <UiInput
          v-model="draft.fileName"
          :label="t('sources.file')"
          :help="t('sources.fileHelp')"
          maxlength="128"
          required
        />
        <UiInput
          v-for="field in controls.numbers"
          :key="field.key"
          v-model="draft[field.key]"
          type="number"
          :min="field.min"
          :max="field.max"
          :label="
            t(`sources.${field.label}`, { min: field.min, max: field.max })
          "
          :help="
            field.key === 'retentionDays' ? t('sources.declaration') : undefined
          "
          required
        />
        <UiInput
          :value="connection.purpose"
          :label="t('sources.purpose')"
          disabled
        />
      </fieldset>
      <UiAlert v-if="error" tone="danger">{{ t(`sources.${error}`) }}</UiAlert>
      <UiButton type="submit" :disabled="!change" :loading="busy">{{
        t("sources.save")
      }}</UiButton>
    </template>
  </form>
</template>
