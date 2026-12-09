<script setup lang="ts">
import { computed, ref, useAttrs } from "vue";
import type { ButtonAction, ButtonVariant, ControlSize } from "../types";
import { recordAction } from "../action-metrics";
import Spinner from "./Spinner.vue";
import Tooltip from "./Tooltip.vue";

defineOptions({ inheritAttrs: false });
const props = withDefaults(
  defineProps<{
    variant?: ButtonVariant;
    selectionTone?: "accent" | "neutral";
    size?: ControlSize;
    type?: "button" | "submit" | "reset";
    disabled?: boolean;
    loading?: boolean;
    loadingLabel?: string;
    pendingLabel?: string;
    tooltip?: string | false;
    action?: ButtonAction;
    iconOnly?: boolean;
    align?: "start" | "center";
  }>(),
  {
    variant: "primary",
    selectionTone: "accent",
    size: "md",
    type: "button",
    disabled: false,
    loading: false,
    iconOnly: false,
    align: "center",
    tooltip: undefined,
    pendingLabel: "Operation in progress",
  },
);
const emit = defineEmits<{
  click: [event: MouseEvent];
  actionError: [error: unknown];
}>();
const attrs = useAttrs();
const element = ref<HTMLButtonElement | null>(null);
const pending = ref(false);
const busy = computed(() => pending.value || props.loading);
const tooltipText = computed(() =>
  props.tooltip === false
    ? ""
    : (props.tooltip ??
      (typeof attrs["aria-label"] === "string" ? attrs["aria-label"] : "")),
);
const variants: Record<ButtonVariant, string> = {
  primary: "cds--btn--primary",
  secondary: "cds--btn--tertiary",
  ghost: "cds--btn--ghost",
  danger: "cds--btn--danger--tertiary",
};
const click = async (event: MouseEvent) => {
  if (props.disabled || busy.value) {
    event.preventDefault();
    event.stopImmediatePropagation();
    return;
  }
  if (!props.action) {
    emit("click", event);
    return;
  }
  event.preventDefault();
  pending.value = true;
  emit("click", event);
  const start = performance.now();
  try {
    await props.action(event);
    recordAction(start, "success");
  } catch (error: unknown) {
    recordAction(start, "failure");
    emit("actionError", error);
  } finally {
    pending.value = false;
  }
};
</script>

<template>
  <button
    ref="element"
    v-bind="attrs"
    data-ui="button"
    :type="type"
    :disabled="disabled"
    :aria-busy="busy"
    :aria-disabled="disabled || busy"
    :data-align="align"
    :data-selection-tone="variant === 'ghost' ? selectionTone : undefined"
    :class="[
      'cds--btn ui-button',
      `cds--layout--size-${size}`,
      variants[variant],
      { 'cds--btn--icon-only': iconOnly, 'cds--btn--disabled': busy },
    ]"
    @click="click"
  >
    <Spinner v-if="busy" />
    <slot v-else name="leading" />
    <span v-if="busy && loadingLabel">{{ loadingLabel }}</span>
    <slot v-else-if="!busy || !iconOnly" />
    <slot name="trailing" />
  </button>
  <span role="status" aria-live="polite" class="sr-only">{{
    busy ? pendingLabel : ""
  }}</span>
  <Tooltip v-if="tooltipText" :target="element" :text="tooltipText" />
</template>
