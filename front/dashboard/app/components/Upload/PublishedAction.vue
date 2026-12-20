<script setup lang="ts">
import { useEventListener } from "@vueuse/core";
import { ArrowUpTrayIcon } from "@heroicons/vue/24/outline";
import { uploadDestinations, type Destination } from "~/services/ingestion";
import { useOnboardingStore } from "~/stores/useOnboarding";

const props = defineProps<{
  target:
    | { pipelineId: string; revisionId: string }
    | { capabilityId: string; capabilityVersion: string };
  disabled?: boolean;
}>();
const { session } = useAccount();
const onboarding = useOnboardingStore();
const active = ref(true);
const open = ref(false);
const busy = ref(false);
const unavailable = ref(false);
const choices = shallowRef<Destination[]>([]);
let pending: AbortController | undefined;
const reset = () => {
  pending?.abort();
  pending = undefined;
  busy.value = false;
  open.value = false;
  unavailable.value = false;
  choices.value = [];
};
const refresh = async (show: boolean) => {
  if (!active.value || !session.value || pending) return;
  const controller = new AbortController();
  pending = controller;
  busy.value = show;
  unavailable.value = false;
  const target = props.target;
  try {
    const available = await uploadDestinations(controller.signal);
    if (controller.signal.aborted) return;
    choices.value = available.filter(
      (item) =>
        item.scope === "pipeline" &&
        ("pipelineId" in target
          ? item.pipelineId === target.pipelineId &&
            item.revisionId === target.revisionId
          : item.capabilityId === target.capabilityId &&
            item.capabilityVersion === target.capabilityVersion),
    );
    open.value = show && choices.value.length > 0;
    unavailable.value = show && !open.value;
  } catch {
    if (!controller.signal.aborted) unavailable.value = show;
  } finally {
    if (controller === pending) {
      busy.value = false;
      pending = undefined;
    }
  }
};
watch(
  [
    () => JSON.stringify(props.target),
    () => session.value?.tenant,
    () => session.value?.subject,
    active,
  ],
  () => {
    reset();
    void refresh(false);
  },
  { immediate: true, flush: "sync" },
);
onActivated(() => {
  active.value = true;
});
onDeactivated(() => {
  active.value = false;
});
onBeforeUnmount(reset);
useEventListener(window, "pengolo-access-invalidated", reset);
</script>
<template>
  <div
    v-if="choices.length || unavailable"
    class="flex flex-wrap items-center gap-2"
  >
    <UiButton
      variant="secondary"
      :disabled="disabled"
      :loading="busy"
      @click="refresh(true)"
    >
      <template #leading
        ><ArrowUpTrayIcon class="size-4" aria-hidden="true"
      /></template>
      {{ $t("transfers.pipeline") }}
    </UiButton>
    <UiAlert v-if="unavailable" tone="danger">{{
      $t("transfers.unavailable")
    }}</UiAlert>
    <UploadStagingModal
      :is-open="open"
      :destinations="choices"
      @close="open = false"
      @success="onboarding.setStepCompleted('ingest')"
    />
  </div>
</template>
