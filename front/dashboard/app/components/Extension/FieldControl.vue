<script setup lang="ts">
import type {
  ExtensionField,
  ExtensionRelease,
  ExtensionValue,
} from "~/utils/extension-ui";

defineOptions({ name: "ExtensionFieldControl" });

const props = defineProps<{
  field: ExtensionField;
  release: ExtensionRelease;
  value?: ExtensionValue;
  recipient?: string;
  busy: boolean;
}>();
const emit = defineEmits<{ change: [value: ExtensionValue | undefined] }>();

const text = computed(() => {
  const value = props.value;
  return typeof value === "string" || typeof value === "number"
    ? String(value)
    : "";
});
const choices = computed(() => (Array.isArray(props.value) ? props.value : []));
const inputType = computed(() => {
  switch (props.field.type) {
    case "email":
      return "email";
    case "number":
    case "integer":
      return "number";
    default:
      return "text";
  }
});
const setChoice = (value: string, checked: boolean | undefined) => {
  const next = new Set(choices.value);
  if (checked) next.add(value);
  else next.delete(value);
  emit("change", [...next]);
};
const changeText = (value: string | undefined) => {
  if (
    (props.field.type === "number" || props.field.type === "integer") &&
    value
  ) {
    const number = Number(value);
    if (Number.isFinite(number)) {
      emit("change", number);
      return;
    }
  }
  emit("change", value);
};

const notice = useId();
</script>

<template>
  <div
    v-if="field.type === 'password'"
    class="cds--layer-two studio-extension-credential"
  >
    <UiAlert :id="notice" tone="warning">
      <p class="studio-extension-label">
        {{ $t("extensionUi.pluginCredential") }}
      </p>
      <p>
        {{ $t("extensionUi.credentialDestination") }}
        <bdi class="studio-extension-identity">{{ release.capabilityId }}</bdi>
      </p>
      <p v-if="recipient">
        {{ $t("extensionUi.requestedRecipient") }}
        <bdi>{{ recipient }}</bdi>
      </p>
      <p>{{ $t("extensionUi.credentialWarning") }}</p>
    </UiAlert>
    <UiInput
      type="password"
      :label="$t('extensionUi.password')"
      :aria-label="$t('extensionUi.password')"
      :aria-describedby="notice"
      autocomplete="new-password"
      :maxlength="4096"
      :model-value="text"
      :required="field.required"
      :disabled="busy"
      @update:model-value="emit('change', $event)"
    />
  </div>
  <fieldset
    v-else-if="field.multiple"
    class="cds--fieldset studio-extension-choices"
    :disabled="busy"
  >
    <legend class="cds--label studio-extension-label">{{ field.label }}</legend>
    <p v-if="field.help" class="studio-extension-description">
      {{ field.help }}
    </p>
    <UiCheckbox
      v-for="option in field.options"
      :key="option.value"
      :model-value="choices.includes(option.value)"
      :label="option.label"
      @update:model-value="setChoice(option.value, $event)"
    />
  </fieldset>
  <UiCheckbox
    v-else-if="field.type === 'boolean'"
    :label="field.label"
    :help="field.help"
    :model-value="value === true"
    :disabled="busy"
    @update:model-value="emit('change', $event)"
  />
  <UiSelect
    v-else-if="field.type === 'select' || field.type === 'resource'"
    :label="field.label"
    :help="field.help"
    :options="field.options"
    :model-value="text"
    :required="field.required"
    :disabled="busy"
    @update:model-value="emit('change', $event)"
  />
  <UiTextarea
    v-else-if="field.type === 'textarea'"
    :label="field.label"
    :help="field.help"
    autocomplete="off"
    :maxlength="4096"
    :model-value="text"
    :required="field.required"
    :disabled="busy"
    @update:model-value="emit('change', $event)"
  />
  <UiInput
    v-else
    :label="field.label"
    :help="field.help"
    :type="inputType"
    autocomplete="off"
    autocapitalize="off"
    :step="
      field.type === 'integer' ? 1 : field.type === 'number' ? 'any' : undefined
    "
    :min="field.min"
    :max="field.max"
    :placeholder="field.placeholder"
    :maxlength="4096"
    :model-value="text"
    :required="field.required"
    :disabled="busy"
    @update:model-value="changeText"
  />
</template>
