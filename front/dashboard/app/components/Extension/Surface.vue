<script setup lang="ts">
import { UiCard, UiDialog, UiTabs } from "@galadril/ui/components";
import {
  extensionResources,
  extensionResults,
  extensionResultRows,
  extensionSubmission,
  extensionVisible,
  type ExtensionEntry,
  type ExtensionField,
  type ExtensionOption,
  type ExtensionRelease,
  type ExtensionValue,
  type ExtensionValues,
} from "~/utils/extension-ui";
import { record } from "../../../shared/records.ts";
import FieldControl from "./FieldControl.vue";
import Records from "./Records.vue";

defineOptions({ name: "ExtensionSurface" });

const props = defineProps<{
  release: ExtensionRelease;
  entry: ExtensionEntry;
  context?: ExtensionValues;
  modelValue?: ExtensionValues;
  initiallyOpen?: boolean;
}>();
const emit = defineEmits<{
  open: [id: string, context: ExtensionValues];
  close: [];
  complete: [];
  "update:modelValue": [value: ExtensionValues];
}>();
const { t } = useI18n();
const api = useExtensionApi(
  props.release.capabilityId,
  props.release.version,
  props.release.revision,
);
const active = ref(false);
const open = ref(false);
const selectedTab = ref("");
const expanded = shallowRef(new Set<string>());
const accordion = useId();
const stage = ref("");
const drafts = shallowRef<ExtensionValues>({});
const projected = shallowRef<ExtensionValues>({});
const rows = shallowRef<ExtensionValues[]>([]);
const options = shallowRef(new Map<string, ExtensionOption[]>());
const loading = ref(false);
const loadError = ref(false);
const invalid = ref(false);
const outcome = ref<"idle" | "running" | "done" | "failed">("idle");
let generation = 0;
let loadingGeneration = 0;

const dialog = computed(
  () => props.entry.kind === "modal" || props.entry.layout === "drawer",
);
const placement = computed((): "right" | "center" =>
  props.entry.layout === "drawer" ? "right" : "center",
);
const containerProps = computed(() =>
  dialog.value
    ? {
        open: open.value,
        title: t("extensionUi.pluginDialog"),
        closeLabel: t("actions.close"),
        placement: placement.value,
        class: "studio-extension-surface",
      }
    : {},
);
const secrets = computed(
  () =>
    new Set(
      props.release.frontend.entries.flatMap((entry) =>
        entry.fields
          .filter((field) => field.type === "password")
          .map((field) => field.id),
      ),
    ),
);
const omitSecrets = (data: ExtensionValues): ExtensionValues =>
  Object.fromEntries(
    Object.entries(data).filter(([id]) => !secrets.value.has(id)),
  );
const inherited = computed(() =>
  omitSecrets({ ...props.modelValue, ...props.context, ...projected.value }),
);
const values = computed<ExtensionValues>(() => {
  const withDefaults: ExtensionValues = {};
  for (const field of props.entry.fields) {
    if (field.context || field.type === "password") continue;
    if (field.default !== undefined) withDefaults[field.id] = field.default;
    else if (field.type === "boolean") withDefaults[field.id] = false;
  }
  return { ...withDefaults, ...inherited.value, ...drafts.value };
});
const visible = computed(() =>
  extensionVisible(props.entry.when, inherited.value),
);
const mounted = computed(
  () => active.value && visible.value && (!dialog.value || open.value),
);
const steps = computed(() =>
  props.entry.steps.filter((step) => extensionVisible(step.when, values.value)),
);
const current = computed(
  () => steps.value.find((step) => step.id === stage.value) ?? steps.value[0],
);
const pageIndex = computed(() =>
  steps.value.findIndex((step) => step === current.value),
);
const lastStep = computed(() => pageIndex.value >= steps.value.length - 1);
const operation = computed(
  () =>
    current.value?.action ?? (lastStep.value ? props.entry.action : undefined),
);
const label = computed(() =>
  current.value && !lastStep.value
    ? t("extensionUi.continue")
    : (props.entry.actionLabel ??
      t(operation.value ? "extensionUi.submit" : "extensionUi.done")),
);
const normalized = computed(() => ({
  ...props.entry,
  fields: props.entry.fields.map((field) => ({
    ...field,
    options: field.optionsAction
      ? (options.value.get(field.optionsAction) ?? [])
      : field.options,
  })),
}));
const fields = computed(() =>
  normalized.value.fields.filter(
    (field) =>
      !field.context &&
      (!field.step || field.step === current.value?.id) &&
      extensionVisible(field.when, values.value),
  ),
);
const fieldGroups = computed(() => {
  const groups = new Map<string, ExtensionField[]>();
  for (const field of fields.value) {
    const group = field.group ?? "";
    const collected = groups.get(group) ?? [];
    collected.push(field);
    groups.set(group, collected);
  }
  return [...groups];
});
const recipient = computed(() => {
  for (const type of ["host", "email"]) {
    for (const field of normalized.value.fields) {
      if (field.type !== type || !extensionVisible(field.when, values.value))
        continue;
      const value = values.value[field.id];
      if (typeof value === "string" && value.trim() && value.length <= 256)
        return value;
    }
  }
  return undefined;
});
const children = computed(() =>
  props.entry.children.flatMap((id) => {
    const entry = props.release.frontend.entries.find(
      (candidate) => candidate.id === id,
    );
    return entry && extensionVisible(entry.when, inherited.value)
      ? [entry]
      : [];
  }),
);
const tabOptions = computed(() =>
  children.value.map(({ id, title }) => ({ value: id, label: title })),
);
const tab = computed(
  () =>
    children.value.find((entry) => entry.id === selectedTab.value) ??
    children.value[0],
);
const setTab = (next: string) => {
  selectedTab.value = next;
};
const target = computed(() => {
  const found = props.release.frontend.entries.find(
    (entry) => entry.id === props.entry.target,
  );
  return found && extensionVisible(found.when, inherited.value)
    ? found
    : undefined;
});
const viewResults = computed(() =>
  props.entry.results.some((result) => !result.hidden),
);
const displayRows = computed(() => {
  if (rows.value.length || props.entry.loadAction) return rows.value;
  const fromContext = extensionResults(props.entry, inherited.value);
  return Object.keys(fromContext).length ? [fromContext] : [];
});
const toggle = (id: string) => {
  const next = new Set(expanded.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  expanded.value = next;
};

const report = (data: unknown) => {
  projected.value = {
    ...projected.value,
    ...omitSecrets(extensionResults(props.entry, data)),
  };
  const items = Array.isArray(data) ? data : record(data).rows;
  rows.value = extensionResultRows(props.entry, items).map(omitSecrets);
};

const load = async (includeRecords = true) => {
  if (!mounted.value) return;
  const choices = new Set(
    fields.value.flatMap((field) => field.optionsAction ?? []),
  );
  const action = includeRecords ? props.entry.loadAction : undefined;
  if (!action && !choices.size) return;
  const sequence = ++loadingGeneration;
  const own = generation;
  loading.value = true;
  loadError.value = false;
  const contextFields = normalized.value.fields.filter(
    (field) => field.context,
  );
  const scope = extensionSubmission(
    normalized.value,
    inherited.value,
    contextFields,
  );
  try {
    if (scope === null) throw new Error("Missing extension context");
    const [available, response] = await Promise.all([
      Promise.all(
        [...choices].map(async (operation) => ({
          operation,
          values: extensionResources(
            await api.operation({ ...scope, operation }),
          ),
        })),
      ),
      action
        ? api.operation({ ...scope, operation: action })
        : Promise.resolve(undefined),
    ]);
    if (own !== generation || sequence !== loadingGeneration) return;
    options.value = new Map(options.value);
    for (const { operation, values } of available)
      options.value.set(operation, values);
    if (action) report(response);
  } catch {
    if (own === generation && sequence === loadingGeneration)
      loadError.value = true;
  } finally {
    if (own === generation && sequence === loadingGeneration)
      loading.value = false;
  }
};

const clear = () => {
  generation++;
  api.cancel();
  drafts.value = {};
  projected.value = {};
  rows.value = [];
  options.value = new Map();
  stage.value = "";
  selectedTab.value = "";
  expanded.value = new Set();
  invalid.value = false;
  loadError.value = false;
  loading.value = false;
  outcome.value = "idle";
};
const setOpen = (next: boolean) => {
  open.value = next;
  if (next) return;
  clear();
  emit("close");
};
const start = () => {
  if (active.value) return;
  open.value = props.initiallyOpen ?? false;
  active.value = true;
};
const stop = () => {
  active.value = false;
  open.value = false;
  clear();
};

watch(
  mounted,
  (show) => {
    if (show) void load();
  },
  { flush: "post" },
);
watch(
  () => current.value?.id,
  (id, prior) => {
    if (mounted.value && prior && id !== prior) void load(false);
  },
  { flush: "post" },
);
onMounted(start);
onActivated(start);
onDeactivated(stop);
onBeforeUnmount(stop);

const update = (field: ExtensionField, value: ExtensionValue | undefined) => {
  if (!mounted.value || field.context || outcome.value === "running") return;
  drafts.value =
    value === undefined
      ? Object.fromEntries(
          Object.entries(drafts.value).filter(([id]) => id !== field.id),
        )
      : { ...drafts.value, [field.id]: value };
  invalid.value = false;
  outcome.value = "idle";
  if (
    props.entry.kind !== "selector" &&
    props.entry.kind !== "parameter_editor"
  )
    return;
  const publicFields = normalized.value.fields.filter(
    (candidate) => candidate.type !== "password",
  );
  const converted = extensionSubmission(
    normalized.value,
    values.value,
    publicFields,
  );
  if (converted) emit("update:modelValue", converted);
};

const navigate = (id: string, row: ExtensionValues = {}) =>
  emit("open", id, omitSecrets({ ...inherited.value, ...row }));
const openRow = (row: ExtensionValues) => {
  if (props.entry.target) navigate(props.entry.target, row);
};
const back = () => {
  const prior = steps.value[pageIndex.value - 1];
  if (!prior || outcome.value === "running") return;
  drafts.value = omitSecrets(drafts.value);
  stage.value = prior.id;
  invalid.value = false;
  outcome.value = "idle";
};
const next = (prior: string | undefined) => {
  const index = props.entry.steps.findIndex((step) => step.id === prior);
  const candidate = props.entry.steps
    .slice(index + 1)
    .find((step) => extensionVisible(step.when, values.value));
  if (candidate) {
    stage.value = candidate.id;
    outcome.value = "idle";
  } else {
    outcome.value = "done";
  }
};

const submit = async () => {
  if (
    !mounted.value ||
    loading.value ||
    loadError.value ||
    outcome.value === "running" ||
    outcome.value === "done"
  )
    return;
  const prior = current.value?.id;
  const action = operation.value;
  if (!action && !prior) return;
  const localFields = normalized.value.fields.filter(
    (field) =>
      field.context ||
      !field.step ||
      field.step === prior ||
      (!!action && action === props.entry.action && field.type !== "password"),
  );
  const data = extensionSubmission(normalized.value, values.value, localFields);
  invalid.value = data === null;
  if (!data) return;
  const credentials = Object.keys(data).some((key) => secrets.value.has(key));
  drafts.value = omitSecrets(drafts.value);
  if (!action) {
    next(prior);
    return;
  }
  const own = generation;
  outcome.value = "running";
  try {
    const payload = await api.operation({ ...data, operation: action });
    if (generation !== own) return;
    if (!credentials) report(payload);
    if (prior) next(prior);
    else outcome.value = "done";
    if (outcome.value === "done") emit("complete");
  } catch {
    if (generation === own) outcome.value = "failed";
  }
};
</script>

<template>
  <div v-if="visible">
    <div v-if="dialog && !open" class="studio-extension-group">
      <p data-plugin-attribution class="studio-extension-description">
        {{ $t("extensionUi.plugin") }}
        <bdi class="studio-extension-identity">{{ release.capabilityId }}</bdi>
        · <bdi>{{ release.version }}</bdi>
      </p>
      <UiButton variant="secondary" @click="setOpen(true)">
        <bdi>{{ entry.title }}</bdi>
      </UiButton>
    </div>
    <component
      :is="dialog ? UiDialog : UiCard"
      v-bind="containerProps"
      @update:open="setOpen"
    >
      <div v-if="mounted" class="studio-extension-stack">
        <p data-plugin-attribution class="studio-extension-description">
          {{ $t("extensionUi.plugin") }}
          <bdi class="studio-extension-identity">{{
            release.capabilityId
          }}</bdi>
          · <bdi>{{ release.version }}</bdi>
        </p>
        <header class="studio-extension-group">
          <h2 class="ui-heading-section studio-extension-title">
            <span
              v-if="entry.icon"
              class="studio-extension-icon"
              :data-icon="entry.icon"
              aria-hidden="true"
            />
            <bdi class="studio-extension-value">{{ entry.title }}</bdi>
          </h2>
          <p v-if="entry.description" class="studio-extension-description">
            <bdi>{{ entry.description }}</bdi>
          </p>
        </header>
        <LazyExtensionStudies v-if="entry.studies" :studies="entry.studies" />
        <template v-if="current">
          <div v-if="steps.length > 1" class="studio-extension-progress">
            <p role="status" class="studio-extension-description">
              {{
                $t("extensionUi.progress", {
                  step: pageIndex + 1,
                  total: steps.length,
                })
              }}
            </p>
            <ol class="cds--progress cds--progress--space-equal" role="list">
              <li
                v-for="(step, index) in steps"
                :key="step.id"
                class="cds--progress-step"
                :class="
                  index < pageIndex
                    ? 'cds--progress-step--complete'
                    : index === pageIndex
                      ? 'cds--progress-step--current'
                      : 'cds--progress-step--incomplete'
                "
                :aria-current="index === pageIndex ? 'step' : undefined"
              >
                <span class="cds--progress-line" aria-hidden="true" />
                <span class="studio-extension-step-icon" aria-hidden="true" />
                <bdi class="cds--progress-label">{{ step.title }}</bdi>
              </li>
            </ol>
          </div>
          <h3 class="ui-heading-section">
            <bdi>{{ current.title }}</bdi>
          </h3>
          <p v-if="current.description" class="studio-extension-description">
            <bdi>{{ current.description }}</bdi>
          </p>
        </template>
        <p v-if="loading" role="status" class="studio-extension-description">
          {{ $t("extensionUi.loading") }}
        </p>
        <UiAlert v-if="loadError" tone="danger">
          {{ $t("extensionUi.loadError") }}
          <UiButton variant="ghost" :action="() => load()">{{
            $t("extensionUi.retry")
          }}</UiButton>
        </UiAlert>
        <Records
          v-if="
            viewResults &&
            (displayRows.length ||
              (!!entry.loadAction && !loading && !loadError))
          "
          :entry="entry"
          :rows="displayRows"
          @open="openRow"
        />
        <form
          v-if="fields.length || operation || current"
          class="studio-extension-stack"
          @submit.prevent="submit"
        >
          <div
            v-for="[group, groupFields] in fieldGroups"
            :key="group"
            class="studio-extension-stack"
            :class="
              entry.layout === 'grid' ? 'studio-extension-columns' : undefined
            "
          >
            <FieldControl
              v-for="field in groupFields"
              :key="field.id"
              :field="field"
              :release="release"
              :recipient="recipient"
              :value="values[field.id]"
              :busy="
                outcome === 'running' ||
                (!!field.optionsAction && (loading || loadError))
              "
              @change="update(field, $event)"
            />
          </div>
          <UiAlert v-if="invalid" tone="danger">{{
            $t("extensionUi.invalid")
          }}</UiAlert>
          <UiAlert v-if="outcome === 'failed'" tone="danger">{{
            $t("extensionUi.actionError")
          }}</UiAlert>
          <UiAlert v-if="outcome === 'done'" tone="success">{{
            $t("extensionUi.completed")
          }}</UiAlert>
          <div v-if="operation || current" class="studio-extension-actions">
            <UiButton
              v-if="pageIndex > 0"
              variant="ghost"
              :disabled="outcome === 'running'"
              @click="back"
            >
              {{ $t("extensionUi.back") }}
            </UiButton>
            <UiButton
              v-else-if="dialog && outcome !== 'done'"
              variant="secondary"
              :disabled="outcome === 'running'"
              @click="setOpen(false)"
            >
              {{ $t("actions.cancel") }}
            </UiButton>
            <UiButton
              type="submit"
              :loading="outcome === 'running'"
              :disabled="loading || loadError || outcome === 'done'"
            >
              <bdi>{{ label }}</bdi>
            </UiButton>
          </div>
        </form>
        <UiButton
          v-if="target && !entry.loadAction"
          variant="secondary"
          @click="navigate(target.id)"
        >
          <bdi>{{ entry.actionLabel ?? entry.title }}</bdi>
        </UiButton>
        <template v-if="entry.layout === 'tabs' && tab">
          <UiTabs
            :label="entry.title"
            :options="tabOptions"
            :model-value="tab.id"
            @update:model-value="setTab"
          />
          <Surface
            :key="tab.id"
            :entry="tab"
            :release="release"
            :context="inherited"
            @open="navigate"
          />
        </template>
        <ul
          v-else-if="entry.layout === 'accordion'"
          class="cds--accordion"
          role="list"
        >
          <li
            v-for="child in children"
            :key="child.id"
            class="cds--accordion__item"
            :class="{ 'cds--accordion__item--active': expanded.has(child.id) }"
          >
            <button
              type="button"
              class="cds--accordion__heading"
              :aria-expanded="expanded.has(child.id)"
              :aria-controls="`${accordion}-${child.id}`"
              @click="toggle(child.id)"
            >
              <span
                class="cds--accordion__arrow studio-extension-chevron"
                aria-hidden="true"
              />
              <bdi class="cds--accordion__title">{{ child.title }}</bdi>
            </button>
            <div
              :id="`${accordion}-${child.id}`"
              class="cds--accordion__content"
            >
              <Surface
                v-if="expanded.has(child.id)"
                :entry="child"
                :release="release"
                :context="inherited"
                @open="navigate"
              />
            </div>
          </li>
        </ul>
        <div
          v-else-if="children.length"
          class="studio-extension-stack"
          :class="
            entry.layout === 'grid' || entry.layout === 'cards'
              ? 'studio-extension-columns'
              : undefined
          "
        >
          <Surface
            v-for="child in children"
            :key="child.id"
            :entry="child"
            :release="release"
            :context="inherited"
            @open="navigate"
          />
        </div>
      </div>
    </component>
  </div>
</template>
