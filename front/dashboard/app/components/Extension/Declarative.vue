<script setup lang="ts">
import type {
  ExtensionEntry,
  ExtensionRelease,
  ExtensionValues,
} from "~/utils/extension-ui";
import { extensionVisible } from "~/utils/extension-ui";
import Surface from "./Surface.vue";

defineOptions({ name: "ExtensionDeclarative" });

const props = defineProps<{
  release: ExtensionRelease;
  entry: ExtensionEntry;
  modelValue?: ExtensionValues;
}>();
const emit = defineEmits<{ "update:modelValue": [value: ExtensionValues] }>();

interface OpenedSurface {
  entry: ExtensionEntry;
  context: ExtensionValues;
}
const history = shallowRef<OpenedSurface[]>([]);
const overlay = shallowRef<OpenedSurface>();
const generation = ref(0);
const overlayCompleted = ref(false);
const selection = computed(() => history.value.at(-1));
const standalone = computed(() => selection.value?.entry ?? props.entry);

const open = (id: string, context: ExtensionValues) => {
  const entry = props.release.frontend.entries.find((item) => item.id === id);
  if (!entry || !extensionVisible(entry.when, context)) return;
  if (entry.kind === "modal" || entry.layout === "drawer") {
    overlayCompleted.value = false;
    overlay.value = { entry, context };
  } else if (history.value.length < 5) {
    overlay.value = undefined;
    history.value = [...history.value, { entry, context }];
  }
};

const reset = () => {
  overlay.value = undefined;
  history.value = [];
  overlayCompleted.value = false;
};
const closeOverlay = () => {
  overlay.value = undefined;
  if (!overlayCompleted.value) return;
  reset();
  generation.value++;
};
const back = () => {
  history.value = history.value.slice(0, -1);
};
onDeactivated(reset);
onBeforeUnmount(reset);
watch(() => [props.release.revision, props.entry.id], reset, { flush: "sync" });
</script>

<template>
  <div class="studio-extension-surface studio-extension-stack">
    <UiButton v-if="selection" variant="ghost" @click="back">
      {{ $t("extensionUi.back") }}
    </UiButton>
    <Surface
      :key="`${generation}/${standalone.id}`"
      :release="release"
      :entry="standalone"
      :context="selection?.context"
      :model-value="selection ? undefined : modelValue"
      @open="open"
      @update:model-value="emit('update:modelValue', $event)"
    />
    <Surface
      v-if="overlay"
      :key="overlay.entry.id"
      :release="release"
      :entry="overlay.entry"
      :context="overlay.context"
      initially-open
      @open="open"
      @complete="overlayCompleted = true"
      @close="closeOverlay"
    />
  </div>
</template>
