<script setup lang="ts">
import { computed, ref } from "vue";
import type { Source } from "../types";
const props = defineProps<{ sources: readonly Source[] }>();
const search = ref("");
const status = ref("all");
const filtered = computed(() =>
  props.sources.filter(
    (source) =>
      (status.value === "all" || source.status === status.value) &&
      `${source.name} ${source.kind}`
        .toLowerCase()
        .includes(search.value.toLowerCase()),
  ),
);

const clear = () => {
  search.value = "";
  status.value = "all";
};
</script>

<template>
  <section
    class="flex min-w-0 flex-col bg-layer"
    aria-labelledby="data-sources-title"
  >
    <header class="px-4 pt-4">
      <h2 id="data-sources-title" class="ui-heading-section">Data sources</h2>
    </header>
    <div class="grid gap-4 p-4 sm:grid-cols-[minmax(0,1fr)_11rem]">
      <UiInput
        v-model="search"
        label="Search sources"
        type="search"
        placeholder="Search by name or type…"
      />
      <UiSelect
        v-model="status"
        label="Status"
        :options="[
          { value: 'all', label: 'All statuses' },
          { value: 'success', label: 'Connected' },
          { value: 'warning', label: 'Needs attention' },
        ]"
      />
    </div>
    <div
      v-if="filtered.length"
      class="overflow-x-auto focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus"
      role="region"
      aria-label="Data source connections"
      tabindex="0"
    >
      <UiTable>
        <caption class="sr-only">
          Data source connections and current status
        </caption>
        <thead>
          <tr>
            <th scope="col" class="px-4 py-3 text-start font-medium">Source</th>
            <th scope="col" class="px-4 py-3 text-start font-medium">Status</th>
            <th scope="col" class="px-4 py-3 text-start font-medium">
              Updated
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="source in filtered" :key="source.name">
            <th scope="row" class="px-4 py-5 text-start font-normal">
              <span class="block font-medium">{{ source.name }}</span
              ><span
                class="mt-1 block whitespace-nowrap text-ui-meta text-muted"
                >{{ source.kind }}</span
              >
            </th>
            <td class="whitespace-nowrap px-4 py-5">
              <UiBadge variant="status" :tone="source.status">{{
                source.statusLabel
              }}</UiBadge>
            </td>
            <td class="whitespace-nowrap px-4 py-5 text-ui-meta text-muted">
              {{ source.updated }}
            </td>
          </tr>
        </tbody>
      </UiTable>
    </div>
    <UiEmptyState
      v-else
      title="No matching sources"
      description="Try a different name or remove a filter to see your connections."
      ><UiButton variant="secondary" @click="clear"
        >Clear filters</UiButton
      ></UiEmptyState
    >
    <p
      class="mt-auto border-t border-layer-border px-4 py-3 text-ui-meta text-muted"
    >
      {{ filtered.length }} of {{ sources.length }} sources
    </p>
  </section>
</template>
