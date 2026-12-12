<script setup lang="ts" generic="T extends string | number | boolean = string">
import { computed, ref, useAttrs } from "vue";
import {
  SelectRoot,
  SelectTrigger,
  SelectValue,
  SelectPortal,
  SelectContent,
  SelectViewport,
  SelectItem,
  SelectItemText,
  SelectItemIndicator,
  SelectScrollUpButton,
  SelectScrollDownButton,
} from "reka-ui";
import type { SelectOption } from "../types";
import { overlayTarget } from "../internal/overlay";
import Field from "./Field.vue";

defineOptions({ inheritAttrs: false });
const props = withDefaults(
  defineProps<{
    id?: string;
    name?: string;
    label?: string;
    placeholder?: string;
    help?: string;
    error?: string;
    required?: boolean;
    disabled?: boolean;
    variant?: "field" | "inline";
    options: readonly SelectOption<T>[];
  }>(),
  { variant: "field" },
);
const model = defineModel<T>();
const attrs = useAttrs();
const ariaInvalid = () =>
  attrs["aria-invalid"] === true || attrs["aria-invalid"] === "true";
const selected = computed({
  get: () => (model.value === undefined ? "" : String(model.value)),
  set: (value: string) => {
    const option = props.options.find(
      (option) => (String(option.value) || "__ui_empty__") === value,
    );
    if (option) model.value = option.value;
  },
});
const placeholderText = computed(
  () =>
    props.placeholder ??
    props.options.find((option) => option.value === "")?.label,
);
const selectedLabel = computed(
  () =>
    props.options.find((option) => String(option.value) === selected.value)
      ?.label,
);
const open = ref(false);
const anchor = ref<HTMLElement | null>(null);
const portalTarget = computed(() => overlayTarget(anchor.value));
</script>

<template>
  <Field
    :id="id"
    :label="label"
    :help="help"
    :error="error"
    :required="required"
    v-slot="field"
  >
    <div
      ref="anchor"
      class="cds--list-box"
      :class="{
        'cds--list-box--inline': variant === 'inline',
        'cds--list-box--expanded': open,
        'cds--list-box--disabled': disabled,
      }"
      :data-invalid="field.invalid || ariaInvalid() ? '' : undefined"
    >
      <SelectRoot
        v-model="selected"
        v-model:open="open"
        :name="name"
        :required="required"
        :disabled="disabled"
      >
        <SelectTrigger
          v-bind="$attrs"
          :id="field.id"
          data-ui="select"
          :aria-invalid="field.invalid || ariaInvalid()"
          :aria-describedby="
            [field.describedby, attrs['aria-describedby']]
              .filter((description) => typeof description === 'string')
              .join(' ') || undefined
          "
          class="cds--list-box__field ui-select-field"
        >
          <SelectValue
            :placeholder="placeholderText"
            class="cds--list-box__label ui-select-label"
            >{{ selectedLabel }}</SelectValue
          >
          <span
            data-ui="select-chevron"
            class="cds--list-box__menu-icon ui-select-chevron"
            :class="{ 'cds--list-box__menu-icon--open': open }"
            aria-hidden="true"
          />
        </SelectTrigger>
        <SelectPortal :to="portalTarget">
          <SelectContent
            @escape-key-down.prevent="open = false"
            data-ui="select-content"
            position="popper"
            align="start"
            :side-offset="6"
            :collision-padding="8"
            class="cds--list-box__menu ui-select-menu"
          >
            <SelectScrollUpButton class="ui-select-scroll">
              <span class="ui-select-chevron-up" aria-hidden="true" />
            </SelectScrollUpButton>
            <SelectViewport>
              <SelectItem
                v-for="option in options"
                :key="String(option.value)"
                :value="String(option.value) || '__ui_empty__'"
                :disabled="option.disabled"
                class="cds--list-box__menu-item"
                :class="{
                  'cds--list-box__menu-item--active':
                    String(option.value) === selected,
                }"
              >
                <SelectItemText class="cds--list-box__menu-item__option">
                  {{ option.label }}
                </SelectItemText>
                <SelectItemIndicator
                  class="cds--list-box__menu-item__selected-icon ui-select-check"
                  aria-hidden="true"
                />
              </SelectItem>
            </SelectViewport>
            <SelectScrollDownButton class="ui-select-scroll">
              <span class="ui-select-chevron-down" aria-hidden="true" />
            </SelectScrollDownButton>
          </SelectContent>
        </SelectPortal>
      </SelectRoot>
    </div>
  </Field>
</template>
