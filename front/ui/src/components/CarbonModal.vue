<script setup lang="ts">
import { onMounted, useTemplateRef, watch } from "vue";

defineOptions({ inheritAttrs: false });

defineProps<{
  title: string;
  description?: string;
  confirmLabel: string;
  cancelLabel?: string;
  confirmDisabled?: boolean;
}>();

const open = defineModel<boolean>("open", { default: false });
const emit = defineEmits<{ submit: [] }>();
const form = useTemplateRef<HTMLFormElement>("form");

onMounted(() => {
  const registration =
    import("@carbon/web-components/es/components/modal/index.js");
  watch(
    open,
    async (visible, _previous, onCleanup) => {
      if (!visible) return;
      let frame = 0;
      let cancelled = false;
      onCleanup(() => {
        cancelled = true;
        cancelAnimationFrame(frame);
      });

      const launcher = document.activeElement;
      await registration;
      if (cancelled) return;
      // The control may still be hidden during Carbon's opening transition.
      // Stop as soon as the user or Carbon has moved focus elsewhere.
      const deadline = performance.now() + 500;
      const focusPrimary = () => {
        if (!open.value || document.activeElement !== launcher) return;
        const primary = form.value?.querySelector<HTMLElement>(
          "[data-modal-primary-focus]",
        );
        if (!primary || primary === launcher) return;
        primary.focus({ preventScroll: true });
        if (document.activeElement === launcher && performance.now() < deadline)
          frame = requestAnimationFrame(focusPrimary);
      };
      frame = requestAnimationFrame(focusPrimary);
    },
    { immediate: true, flush: "post" },
  );
});

const submit = () => {
  form.value?.requestSubmit();
};

const close = () => {
  open.value = false;
};

/** Leave dismissal of a portalled listbox to its own keyboard handler. */
const beforeClose = (event: Event) => {
  if (!(event instanceof CustomEvent)) return;
  const detail: unknown = event.detail;
  if (!detail || typeof detail !== "object" || !("triggeredBy" in detail))
    return;
  const target = detail.triggeredBy;
  if (
    target instanceof Element &&
    target.closest('[role="listbox"], [role="combobox"][aria-expanded="true"]')
  )
    event.preventDefault();
};
</script>

<template>
  <Teleport to="body">
    <component
      :is="'cds-modal'"
      v-bind="$attrs"
      :aria-label="title"
      :open.prop="open"
      prevent-close-on-click-outside
      size="sm"
      @cds-modal-beingclosed="beforeClose"
      @cds-modal-closed="close"
    >
      <component :is="'cds-modal-header'">
        <component :is="'cds-modal-close-button'" />
        <component :is="'cds-modal-heading'">{{ title }}</component>
      </component>
      <component :is="'cds-modal-body'">
        <component v-if="description" :is="'cds-modal-body-content'">
          {{ description }}
        </component>
        <form ref="form" class="space-y-4" @submit.prevent="emit('submit')">
          <slot />
          <button type="submit" :disabled="confirmDisabled" hidden />
        </form>
      </component>
      <component :is="'cds-modal-footer'">
        <component
          :is="'cds-modal-footer-button'"
          kind="secondary"
          type="button"
          @click="close"
        >
          {{ cancelLabel ?? "Cancel" }}
        </component>
        <component
          :is="'cds-modal-footer-button'"
          kind="primary"
          type="button"
          :disabled.prop="confirmDisabled"
          @click="submit"
        >
          {{ confirmLabel }}
        </component>
      </component>
    </component>
  </Teleport>
</template>

<style>
cds-modal:not(:defined) {
  display: none;
}
</style>
