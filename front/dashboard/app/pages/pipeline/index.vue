<script setup lang="ts">
import { useOnboardingStore } from "~/stores/useOnboarding";
import type { PipelineSummary } from "~/utils/pipeline";
const catalog = usePipelineCatalog();
const items = shallowRef<PipelineSummary[]>([]);
const loading = ref(false);
const failed = ref(false);
const denied = ref(false);
const search = ref(""),
  state = ref("all");
const { t } = useI18n();
const filtered = computed(() =>
  items.value.filter(
    (item) =>
      (state.value === "all" || (item.lifecycle ?? "draft") === state.value) &&
      `${item.name} ${item.pipeline_id} ${(item.branch_names ?? []).join(" ")}`
        .toLocaleLowerCase()
        .includes(search.value.trim().toLocaleLowerCase()),
  ),
);
let epoch = 0;
async function refresh() {
  const request = ++epoch;
  loading.value = true;
  failed.value = false;
  denied.value = false;
  try {
    const result = await catalog.browse();
    if (result.length) useOnboardingStore().setStepCompleted("pipeline");
    if (request === epoch) items.value = result;
  } catch (error) {
    if (request === epoch) {
      failed.value = true;
      denied.value = error instanceof Error && error.message === "FORBIDDEN";
    }
  } finally {
    if (request === epoch) loading.value = false;
  }
}
onActivated(() => {
  void refresh();
});
onDeactivated(() => {
  epoch++;
  catalog.cancel();
  items.value = [];
});
</script>
<template>
  <section class="space-y-6 p-4 sm:p-6 lg:p-8">
    <UiPageHeader
      :title="$t('pipeline.library.title')"
      :description="$t('pipeline.library.description')"
    >
      <template #actions>
        <NuxtLink to="/ontology" class="cds--btn cds--btn--ghost cds--btn--md">
          {{ $t("gol.catalog") }}
        </NuxtLink>
        <NuxtLink
          to="/pipeline/new"
          class="cds--btn cds--btn--primary cds--btn--md"
        >
          {{ $t("pipeline.library.create") }}
        </NuxtLink>
      </template>
    </UiPageHeader>
    <UiAlert v-if="failed" tone="danger"
      >{{
        $t(
          denied ? "pipeline.library.forbidden" : "pipeline.library.loadError",
        )
      }}<UiButton variant="ghost" :disabled="loading" @click="refresh">{{
        $t("pipeline.library.retry")
      }}</UiButton></UiAlert
    >
    <p v-if="loading" role="status" class="text-muted">
      {{ $t("pipeline.library.loading") }}
    </p>
    <p
      v-else-if="!items.length && !failed"
      class="rounded-panel border border-border bg-surface p-6 text-muted"
    >
      {{ $t("pipeline.library.empty") }}
    </p>
    <div class="bg-layer">
      <div class="grid items-end gap-4 p-4 sm:grid-cols-[minmax(0,1fr)_12rem]">
        <UiInput
          v-model="search"
          :label="$t('pipeline.library.search')"
          class="min-w-0 flex-1"
        /><UiSelect
          v-model="state"
          :label="$t('pipeline.library.status')"
          :options="[
            { value: 'all', label: t('pipeline.library.allStates') },
            ...['draft', 'approved', 'published', 'deployed'].map((value) => ({
              value,
              label: t(`pipeline.lifecycle.states.${value}`),
            })),
          ]"
        />
      </div>
      <p
        v-if="items.length && !filtered.length"
        class="border-t border-layer-border p-4 text-ui text-muted"
      >
        {{ $t("pipeline.library.filteredEmpty") }}
      </p>
      <div
        v-if="filtered.length"
        role="region"
        :aria-label="$t('pipeline.library.title')"
        tabindex="0"
        class="overflow-x-auto focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus"
      >
        <UiTable>
          <thead>
            <tr>
              <th scope="col" class="p-4 text-start font-medium">
                {{ $t("pipeline.header.pipeline_name") }}
              </th>
              <th scope="col" class="p-4 text-start font-medium">
                {{ $t("pipeline.library.branches") }}
              </th>
              <th scope="col" class="p-4 text-start font-medium">
                {{ $t("pipeline.library.revision") }}
              </th>
              <th scope="col" class="p-4 text-start font-medium">
                {{ $t("pipeline.library.status") }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in filtered" :key="item.pipeline_id">
              <th scope="row" class="p-4 text-start font-medium">
                <NuxtLink
                  :to="`/pipeline/${encodeURIComponent(item.pipeline_id)}`"
                  class="text-primary-foreground hover:underline"
                  >{{ item.name }}</NuxtLink
                >
                <p class="mt-1 text-xs font-normal text-muted">
                  {{ item.pipeline_id }}
                </p>
              </th>
              <td class="p-4">
                <PipelineBranchSummary
                  :pipeline-id="item.pipeline_id"
                  :revision="item.head_revision_id"
                  :names="item.branch_names ?? ['main']"
                />
              </td>
              <td class="p-4 font-mono text-xs text-muted">
                {{ item.head_revision_id.slice(0, 12) }}
              </td>
              <td class="p-4">
                <UiBadge
                  variant="status"
                  :tone="
                    item.lifecycle === 'deployed'
                      ? 'success'
                      : item.lifecycle === 'approved'
                        ? 'info'
                        : 'neutral'
                  "
                  >{{
                    $t(`pipeline.lifecycle.states.${item.lifecycle ?? "draft"}`)
                  }}</UiBadge
                >
              </td>
            </tr>
          </tbody>
        </UiTable>
      </div>
    </div>
  </section>
</template>
