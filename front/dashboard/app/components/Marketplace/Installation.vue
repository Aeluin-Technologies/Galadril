<script setup lang="ts">
import { UiTable } from "@galadril/ui/components";
import {
  validInstallationParameters,
  type InstallationInput,
  type InstallationParameters,
  type MarketplaceRelease,
} from "~/utils/marketplace";

defineOptions({ name: "MarketplaceInstallation" });

const props = defineProps<{
  release: MarketplaceRelease;
  releases: readonly MarketplaceRelease[];
  pending: boolean;
  initial: InstallationParameters;
  replacing?: MarketplaceRelease;
  editing: boolean;
}>();
const emit = defineEmits<{
  close: [];
  save: [parameters: InstallationParameters];
  confirm: [parameters: InstallationParameters, resume: boolean];
}>();
const { t } = useI18n();
const installation = computed(() => props.release.marketplace.installation);
const inputs = computed(() => installation.value?.inputs ?? []);
const previous = computed(
  () =>
    props.replacing ??
    (props.release.parameters || props.editing ? props.release : undefined),
);
const formId = useId();
const heading = ref<HTMLElement>();
const reviewing = ref(false);
const approved = ref(false);
const recovery = ref("");
const recoverable = computed(
  () =>
    props.release.state === "disabled" &&
    !!props.release.installationId &&
    !props.replacing,
);
const ready = computed(() => !recoverable.value || !!recovery.value);
const attempted = ref<"none" | "save" | "review">("none");
const startingValues: InstallationParameters = {};
for (const { id } of inputs.value) {
  const value = props.initial[id];
  if (Object.hasOwn(props.initial, id) && value !== undefined)
    startingValues[id] = value;
}
const raw = shallowRef(startingValues);

const dependencyList = (release: MarketplaceRelease | undefined) =>
  (release?.marketplace.installation?.dependencies ?? []).map(
    ({ capabilityId, version }) => `${capabilityId} · ${version}`,
  );
const dependencies = computed(() =>
  (installation.value?.dependencies ?? []).map(({ capabilityId, version }) => ({
    capabilityId,
    version,
    ready: props.releases.some(
      (release) =>
        release.capabilityId === capabilityId &&
        release.version === version &&
        release.state === "active" &&
        (props.replacing?.capabilityId !== capabilityId ||
          props.replacing?.version !== version),
    ),
  })),
);
const dependenciesReady = computed(() =>
  dependencies.value.every(({ ready }) => ready),
);
const booleanOptions = computed(() => [
  { value: "yes", label: t("extensionUi.yes") },
  { value: "no", label: t("extensionUi.no") },
]);
const inputValue = (field: InstallationInput): string => {
  const value = raw.value[field.id];
  if (typeof value === "boolean") {
    return value ? "yes" : "no";
  }
  return value === undefined ? "" : String(value);
};
const updateField = (
  field: InstallationInput,
  value: string | number | undefined,
) => {
  if (props.pending || reviewing.value) return;
  if (value === undefined || value === "") {
    raw.value = Object.fromEntries(
      Object.entries(raw.value).filter(([id]) => id !== field.id),
    );
  } else {
    if (field.type === "boolean" && value !== "yes" && value !== "no") return;
    raw.value = {
      ...raw.value,
      [field.id]: field.type === "boolean" ? value === "yes" : value,
    };
  }
};
const normalized = (
  field: InstallationInput,
  rawValue: InstallationParameters[string],
): InstallationParameters[string] | undefined => {
  if (field.type !== "integer") return rawValue;
  if (typeof rawValue === "number") return rawValue;
  if (typeof rawValue !== "string" || !/^-?[0-9]+$/.test(rawValue))
    return undefined;
  const number = Number(rawValue);
  return Number.isSafeInteger(number) ? number : undefined;
};
const review = computed(() => {
  const parameters: InstallationParameters = {};
  const invalid = new Set<string>();
  const missing = new Set<string>();
  const definition = installation.value;
  if (!definition) return { parameters, invalid, missing };

  for (const field of inputs.value) {
    const value = raw.value[field.id];
    if (value === undefined || value === "") {
      if (field.required) missing.add(field.id);
      continue;
    }
    const candidate = normalized(field, value);
    if (
      candidate === undefined ||
      !validInstallationParameters(
        {
          ...props.release.marketplace,
          installation: { ...definition, inputs: [field] },
        },
        { [field.id]: candidate },
      )
    ) {
      invalid.add(field.id);
      continue;
    }
    parameters[field.id] = candidate;
  }
  return { parameters, invalid, missing };
});
const errorFor = (id: string): string | undefined => {
  if (attempted.value !== "none" && review.value.invalid.has(id))
    return t("marketplace.draft.invalidInput");
  if (attempted.value === "review" && review.value.missing.has(id))
    return t("marketplace.draft.requiredInput");
  return undefined;
};
const valid = computed(
  () =>
    review.value.invalid.size === 0 &&
    validInstallationParameters(
      props.release.marketplace,
      review.value.parameters,
    ),
);
const allowed = computed(() => props.release.canManage && !props.pending);
const save = () => {
  if (!allowed.value) return;
  attempted.value = "save";
  if (review.value.invalid.size === 0)
    emit("save", { ...review.value.parameters });
};
const advance = async () => {
  if (!allowed.value) return;
  attempted.value = "review";
  if (!valid.value || !dependenciesReady.value) return;
  approved.value = false;
  reviewing.value = true;
  await nextTick();
  heading.value?.focus();
};
const back = async () => {
  approved.value = false;
  reviewing.value = false;
  await nextTick();
  heading.value?.focus();
};
const confirm = () => {
  if (
    !allowed.value ||
    !reviewing.value ||
    !approved.value ||
    !ready.value ||
    !valid.value ||
    !dependenciesReady.value
  )
    return;
  emit("confirm", { ...review.value.parameters }, recovery.value === "resume");
};

const display = (value: InstallationParameters[string] | undefined) =>
  typeof value === "boolean"
    ? t(value ? "extensionUi.yes" : "extensionUi.no")
    : (value ?? t("marketplace.draft.noValue"));
const changes = computed(() => {
  const fields = new Map<string, string>(
    previous.value?.marketplace.installation?.inputs.map((field) => [
      field.id,
      field.label,
    ]) ?? [],
  );
  for (const field of inputs.value) fields.set(field.id, field.label);
  return Array.from(fields, ([id, label]) => {
    const before = previous.value?.parameters?.[id];
    const after = review.value.parameters[id];
    return {
      id,
      label,
      before: display(before),
      after: display(after),
      changed: before !== after,
    };
  });
});
const scope = computed(() => {
  const before = previous.value?.marketplace;
  const after = props.release.marketplace;
  return [
    {
      id: "permissions",
      label: t("marketplace.permissions"),
      before: before?.permissions,
      after: after.permissions,
    },
    {
      id: "data",
      label: t("marketplace.dataCategories"),
      before: before?.dataCategories,
      after: after.dataCategories,
    },
    {
      id: "destinations",
      label: t("marketplace.destinations"),
      before: before?.destinations,
      after: after.destinations,
    },
    {
      id: "dependencies",
      label: t("marketplace.draft.dependencies"),
      before: dependencyList(previous.value),
      after: dependencyList(props.release),
    },
    {
      id: "outputs",
      label: t("marketplace.draft.outputs"),
      before: before?.installation?.outputs,
      after: after.installation?.outputs,
    },
  ].map(({ before, after, ...item }) => ({
    ...item,
    keeps: after?.filter((item) => before?.includes(item)) ?? [],
    adds: after?.filter((item) => !before?.includes(item)) ?? [],
    removes: before?.filter((item) => !after?.includes(item)) ?? [],
  }));
});
const title = computed(() =>
  t(
    reviewing.value
      ? "marketplace.draft.review"
      : props.editing
        ? "marketplace.draft.edit"
        : "marketplace.draft.configure",
  ),
);
const submitLabel = computed(() =>
  t(
    props.editing
      ? "marketplace.draft.saveConfiguration"
      : props.replacing
        ? "marketplace.draft.update"
        : "marketplace.draft.activate",
  ),
);
</script>

<template>
  <UiDialog
    :close-label="$t('marketplace.close')"
    class="studio-extension-surface installation-dialog"
    open
    size="wide"
    :title="title"
    :dismissible="!pending"
    @close="emit('close')"
  >
    <div class="installation-body">
      <header ref="heading" tabindex="-1" class="installation-identity">
        <h2 class="ui-heading-section marketplace-break">
          <bdi>{{ release.marketplace.name }}</bdi>
        </h2>
        <p class="marketplace-secondary marketplace-break">
          <bdi>{{ release.marketplace.publisher }}</bdi>
          · <bdi>{{ release.capabilityId }}</bdi> ·
          <bdi>{{ release.version }}</bdi>
        </p>
      </header>

      <form
        v-if="!reviewing"
        :id="formId"
        class="installation-form"
        novalidate
        @submit.prevent="advance"
      >
        <p>
          {{
            $t(
              inputs.length
                ? "marketplace.draft.configureHelp"
                : "marketplace.draft.noInputs",
            )
          }}
        </p>
        <fieldset
          v-if="inputs.length"
          class="cds--fieldset installation-fields"
        >
          <legend class="cds--label">
            {{ $t("marketplace.draft.parameters") }}
          </legend>
          <div class="installation-field-grid">
            <template v-for="field in inputs" :key="field.id">
              <UiSelect
                v-if="field.type === 'select' || field.type === 'boolean'"
                :label="field.label"
                :options="
                  field.type === 'boolean'
                    ? booleanOptions
                    : field.options.map((option) => ({
                        value: option,
                        label: option,
                      }))
                "
                :model-value="inputValue(field)"
                :placeholder="$t('marketplace.draft.choose')"
                :error="errorFor(field.id)"
                :required="field.required"
                :disabled="!allowed"
                @update:model-value="updateField(field, $event)"
              />
              <UiInput
                v-else
                :label="field.label"
                :type="field.type === 'integer' ? 'number' : 'text'"
                :min="field.type === 'integer' ? field.min : undefined"
                :max="field.type === 'integer' ? field.max : undefined"
                :step="field.type === 'integer' ? 1 : undefined"
                :maxlength="field.type === 'text' ? 128 : undefined"
                autocomplete="off"
                :model-value="inputValue(field)"
                :error="errorFor(field.id)"
                :required="field.required"
                :disabled="!allowed"
                @update:model-value="updateField(field, $event)"
              />
            </template>
          </div>
        </fieldset>
        <section v-if="dependencies.length" class="installation-dependencies">
          <h3 class="ui-heading-section">
            {{ $t("marketplace.draft.dependencies") }}
          </h3>
          <ul class="installation-dependency-list" role="list">
            <li
              v-for="dependency in dependencies"
              :key="dependency.capabilityId"
            >
              <bdi
                >{{ dependency.capabilityId }} · {{ dependency.version }}</bdi
              >
              <UiBadge :tone="dependency.ready ? 'success' : 'warning'">{{
                $t(
                  dependency.ready
                    ? "marketplace.state.active"
                    : "marketplace.draft.dependencyUnavailable",
                )
              }}</UiBadge>
            </li>
          </ul>
        </section>
        <UiAlert
          v-if="attempted === 'review' && !dependenciesReady"
          tone="warning"
        >
          {{ $t("marketplace.draft.dependenciesRequired") }}
        </UiAlert>
        <UiAlert v-if="attempted === 'review' && !valid" tone="danger">
          {{ $t("marketplace.draft.invalid") }}
        </UiAlert>
      </form>

      <section v-else class="installation-review">
        <p>{{ $t("marketplace.draft.reviewHelp") }}</p>
        <dl v-if="replacing" class="installation-transition cds--tile">
          <div>
            <dt class="marketplace-label">
              {{ $t("marketplace.draft.previousVersion") }}
            </dt>
            <dd>
              <bdi>{{ replacing.version }}</bdi>
            </dd>
          </div>
          <div>
            <dt class="marketplace-label">
              {{ $t("marketplace.draft.newVersion") }}
            </dt>
            <dd>
              <bdi>{{ release.version }}</bdi>
            </dd>
          </div>
        </dl>
        <div v-if="changes.length" class="marketplace-table-scroll">
          <UiTable :aria-label="$t('marketplace.draft.parameters')">
            <thead>
              <tr>
                <th scope="col">{{ $t("marketplace.draft.parameters") }}</th>
                <th v-if="previous" scope="col">
                  {{ $t("marketplace.draft.before") }}
                </th>
                <th scope="col">{{ $t("marketplace.draft.after") }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="change in changes" :key="change.id">
                <th scope="row">
                  <bdi>{{ change.label }}</bdi>
                </th>
                <td v-if="previous">
                  <bdi>{{ change.before }}</bdi>
                </td>
                <td>
                  <bdi>{{ change.after }}</bdi>
                  <UiBadge
                    v-if="previous && change.changed"
                    class="installation-change-marker"
                    tone="info"
                  >
                    {{ $t("marketplace.draft.changed") }}
                  </UiBadge>
                </td>
              </tr>
            </tbody>
          </UiTable>
        </div>
        <dl class="installation-scope cds--tile">
          <div v-for="group in scope" :key="group.id">
            <dt class="marketplace-label">{{ group.label }}</dt>
            <dd
              v-if="
                !group.keeps.length &&
                !group.adds.length &&
                !group.removes.length
              "
              class="marketplace-secondary"
            >
              {{ $t("marketplace.notDeclared") }}
            </dd>
            <dd v-else>
              <ul class="marketplace-list">
                <li v-for="name in group.keeps" :key="name">
                  <bdi>{{ name }}</bdi>
                </li>
                <li v-for="name in group.adds" :key="name">
                  <bdi>{{ name }}</bdi>
                  <UiBadge
                    v-if="previous"
                    class="installation-change-marker"
                    tone="success"
                    >{{ $t("marketplace.draft.added") }}</UiBadge
                  >
                </li>
                <li v-for="name in group.removes" :key="name">
                  <bdi>{{ name }}</bdi>
                  <UiBadge class="installation-change-marker" tone="warning">{{
                    $t("marketplace.draft.removed")
                  }}</UiBadge>
                </li>
              </ul>
            </dd>
          </div>
        </dl>
        <UiAlert v-if="!dependenciesReady" tone="warning">
          {{ $t("marketplace.draft.dependenciesRequired") }}
        </UiAlert>
        <MarketplaceRecovery
          v-if="recoverable"
          v-model="recovery"
          :pending="pending"
        />
        <UiCheckbox
          v-model="approved"
          :label="$t('marketplace.draft.consent')"
          :disabled="!allowed"
        />
      </section>
    </div>

    <template #footer>
      <UiButton
        v-if="!reviewing"
        variant="secondary"
        :disabled="!allowed"
        @click="save"
      >
        {{ $t("marketplace.draft.saveDraft") }}
      </UiButton>
      <UiButton
        v-if="!reviewing"
        type="submit"
        :form="formId"
        :disabled="!allowed"
      >
        {{ $t("marketplace.draft.review") }}
      </UiButton>
      <UiButton
        v-if="reviewing"
        variant="secondary"
        :disabled="pending"
        @click="back"
      >
        {{ $t("marketplace.draft.back") }}
      </UiButton>
      <UiButton
        v-if="reviewing"
        :disabled="
          !ready || !approved || !valid || !dependenciesReady || !allowed
        "
        :loading="pending"
        @click="confirm"
      >
        {{ submitLabel }}
      </UiButton>
    </template>
  </UiDialog>
</template>
