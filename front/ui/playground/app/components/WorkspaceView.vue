<script setup lang="ts">
import { ref } from "vue";
import { PencilSquareIcon } from "@heroicons/vue/24/outline";
import type { Tone } from "../../../src/types";
import type { Source } from "../types";

const sources: readonly Source[] = [
  {
    name: "Customer directory",
    detail: "Identity & organization",
    kind: "PostgreSQL",
    status: "success",
    statusLabel: "Connected",
    updated: "Just now",
  },
  {
    name: "Warehouse events",
    detail: "Logistics & field operations",
    kind: "Event stream",
    status: "warning",
    statusLabel: "Needs attention",
    updated: "8 min ago",
  },
  {
    name: "Document library",
    detail: "Knowledge & supporting files",
    kind: "Object storage",
    status: "success",
    statusLabel: "Connected",
    updated: "2 min ago",
  },
];
const notify = ref(true);
const name = ref("European operations");
const draft = ref("");
const error = ref("");
const renameOpen = ref(false);
const createOpen = ref(false);
const inspectorOpen = ref(false);
const syncCount = ref(0);
const failureCount = ref(0);
const feedback = ref<{ title: string; tone: Tone } | null>(null);
const rename = () => {
  draft.value = name.value;
  error.value = "";
  renameOpen.value = true;
};

const save = () => {
  if (!draft.value.trim()) {
    error.value = "Enter a workspace name.";
    return;
  }
  name.value = draft.value.trim();
  renameOpen.value = false;
  feedback.value = { title: "Workspace renamed", tone: "success" };
};

/** Simulates a local request so the gallery demonstrates pending and result states. */
const synchronize = async () => {
  feedback.value = null;
  await new Promise<void>((resolve) => setTimeout(resolve, 800));
  syncCount.value++;
  feedback.value = { title: "Sources synchronized", tone: "success" };
};

const fail = (): Promise<never> => {
  failureCount.value++;
  return Promise.reject(new Error("Demonstration failure"));
};

const failed = () => {
  feedback.value = {
    title: "The operation failed. Try again.",
    tone: "danger",
  };
};

defineExpose({
  synchronize,
  create: () => {
    createOpen.value = true;
  },
});
</script>

<template>
  <div>
    <div
      class="operations-grid cds--css-grid cds--css-grid--full-width ui-workspace-grid"
    >
      <dl
        class="operations-metrics cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-16"
      >
        <div
          class="cds--sm:col-span-4 cds--md:col-span-3 cds--lg:col-span-5 min-w-0 bg-layer p-4"
        >
          <dt class="text-ui text-muted">Configured sources</dt>
          <dd class="ui-kpi-value mt-2">3</dd>
          <dd class="mt-2 text-ui-meta text-muted">
            2 connected · 1 needs attention
          </dd>
        </div>
        <div
          class="cds--sm:col-span-4 cds--md:col-span-3 cds--lg:col-span-6 min-w-0 bg-layer p-4"
        >
          <dt class="text-ui text-muted">Records processed</dt>
          <dd class="ui-kpi-value mt-2">128,402</dd>
          <dd class="mt-2 text-ui-meta text-muted">
            <span class="text-success">+12.8%</span> since yesterday
          </dd>
        </div>
        <div
          class="cds--sm:col-span-4 cds--md:col-span-2 cds--lg:col-span-5 min-w-0 bg-layer p-4"
        >
          <dt class="text-ui text-muted">Last synchronization</dt>
          <dd class="ui-kpi-value mt-2">Just now</dd>
          <dd class="mt-2 text-ui-meta text-muted">Next check in 5 minutes</dd>
        </div>
      </dl>
      <UiAlert
        v-if="feedback"
        class="cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-16"
        :tone="feedback.tone"
        :title="feedback.title"
      />
      <DataSources
        id="data-sources"
        class="cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-11 min-w-0"
        :sources="sources"
      />
      <aside
        class="operations-settings cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-5 min-w-0"
        aria-label="Workspace settings"
      >
        <section class="flex flex-col items-start bg-layer p-4">
          <h2 class="ui-heading-section mb-4">Workspace</h2>
          <div class="flex w-full items-start justify-between gap-2">
            <div class="min-w-0">
              <p class="text-ui-meta text-muted">Name</p>
              <h3 class="mt-1 break-words font-semibold">{{ name }}</h3>
            </div>
            <UiIconButton
              :icon="PencilSquareIcon"
              label="Rename workspace"
              @click="rename"
            />
          </div>
          <UiButton variant="ghost" class="mt-4" @click="inspectorOpen = true">
            Inspect workspace
          </UiButton>
          <div class="mt-auto w-full pt-5">
            <div class="mb-5 border-t border-border" />
            <UiCheckbox
              v-model="notify"
              label="Notify me about failures"
              help="Receive a notification when a source needs attention."
            />
          </div>
        </section>
        <UiAlert tone="warning" title="One source needs attention"
          >Warehouse events has not sent data for 8 minutes. Check its
          connection.</UiAlert
        >
        <details class="rounded-panel border border-border bg-surface p-4">
          <summary
            class="cursor-pointer rounded-control text-ui-meta font-medium text-muted focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus"
          >
            Interaction examples
          </summary>
          <div class="mt-4 space-y-3">
            <UiButton variant="danger" :action="fail" @action-error="failed"
              >Test an error</UiButton
            >
            <p class="text-ui-meta text-muted">
              Successful requests:
              <span data-testid="sync-count">{{ syncCount }}</span> · Error
              requests:
              <span data-testid="failure-count">{{ failureCount }}</span>
            </p>
          </div>
        </details>
      </aside>
    </div>
    <UiInspector v-model:open="inspectorOpen" title="Workspace details">
      <dl class="space-y-2">
        <dt class="text-ui-meta text-muted">Name</dt>
        <dd>{{ name }}</dd>
      </dl>
    </UiInspector>
    <UiDialog
      v-model:open="renameOpen"
      title="Rename workspace"
      description="Choose a clear name so your team can find this workspace."
    >
      <form id="rename-workspace" novalidate @submit.prevent="save">
        <UiInput
          v-model="draft"
          label="Workspace name"
          :error="error"
          autofocus
          required
          maxlength="80"
          @update:model-value="error = ''"
        />
      </form>
      <template #footer>
        <button
          type="button"
          class="cds--btn cds--btn--secondary"
          @click="renameOpen = false"
        >
          Cancel
        </button>
        <UiButton type="submit" form="rename-workspace">Save changes</UiButton>
      </template>
    </UiDialog>
    <UiDialog
      v-model:open="createOpen"
      title="Connect a data source"
      description="Choose the connection type for your next source."
    >
      <UiAlert title="Demonstration environment"
        >This example uses local data. No connection will be created.</UiAlert
      >
      <template #footer
        ><UiButton variant="secondary" @click="createOpen = false"
          >Close</UiButton
        ></template
      >
    </UiDialog>
  </div>
</template>

<style scoped>
.operations-grid {
  gap: var(--ui-space-05);
}

.operations-metrics {
  display: grid;
  grid-template-columns: subgrid;
  row-gap: var(--ui-space-05);
}

.operations-settings {
  display: grid;
  grid-template-rows: 1fr auto auto;
  gap: var(--ui-space-05);
}
</style>
