<script setup lang="ts">
import { signalTone, sources } from "~/components/operations/fixtures";
import type { DemoSource } from "~/components/operations/fixtures";
import { company } from "~/data/company";

const search = ref("");
const connector = ref("");
const inspectorOpen = ref(false);
const inspectedSource = shallowRef<DemoSource>();
const inspect = (source: DemoSource) => {
  inspectedSource.value = source;
  inspectorOpen.value = true;
};
const options = [
  { label: "All connectors", value: "" },
  ...sources.map((source) => ({
    label: source.connector,
    value: source.connector,
  })),
];
const matches = computed(() => {
  const query = search.value.trim().toLowerCase();
  return sources.filter(
    (source) =>
      (!connector.value || source.connector === connector.value) &&
      [source.name, source.owner, source.connector].some((value) =>
        value.toLowerCase().includes(query),
      ),
  );
});
</script>

<template>
  <div class="space-y-6">
    <UiPageHeader
      eyebrow="Explore / Data sources"
      title="Data sources"
      :description="`Find acquisition sources and inspect their ingestion, quality and downstream use in ${company.name}.`"
    />

    <section class="min-w-0 bg-surface">
      <div class="grid gap-4 p-4 sm:grid-cols-2 sm:items-end">
        <UiSearch v-model="search" label="Find a source" />
        <UiSelect v-model="connector" label="Connector" :options="options" />
      </div>
      <div
        v-if="matches.length"
        class="relative overflow-x-auto"
        role="region"
        aria-label="Source catalogue table"
        tabindex="0"
      >
        <UiTable>
          <caption class="sr-only">
            Source and connector catalogue
          </caption>
          <thead>
            <tr>
              <th scope="col">Source</th>
              <th scope="col">Connector</th>
              <th scope="col">Owner</th>
              <th scope="col">Index state</th>
              <th scope="col"><span class="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="source in matches" :key="source.id">
              <th scope="row">
                <NuxtLink
                  :to="`/explore/sources/${source.id}`"
                  class="cds--link"
                  >{{ source.name }}</NuxtLink
                >
              </th>
              <td>{{ source.connector }}</td>
              <td>{{ source.owner }}</td>
              <td>
                <UiBadge :tone="signalTone[source.state]" variant="status">{{
                  source.state
                }}</UiBadge>
              </td>
              <td>
                <UiButton
                  variant="ghost"
                  size="sm"
                  :aria-label="`Preview ${source.name}`"
                  @click="inspect(source)"
                  >Preview</UiButton
                >
              </td>
            </tr>
          </tbody>
        </UiTable>
      </div>
      <UiEmptyState
        v-else
        title="No matching sources"
        description="Change your search or connector filter."
      >
        <UiButton
          variant="ghost"
          @click="
            search = '';
            connector = '';
          "
          >Clear filters</UiButton
        >
      </UiEmptyState>
    </section>

    <UiInspector v-model:open="inspectorOpen" title="Source preview">
      <div v-if="inspectedSource" class="space-y-4 p-4 text-ui">
        <h2 class="ui-heading-section">{{ inspectedSource.name }}</h2>
        <p>{{ inspectedSource.description }}</p>
        <dl class="space-y-3">
          <div>
            <dt class="text-muted">Connector</dt>
            <dd>{{ inspectedSource.connector }}</dd>
          </div>
          <div>
            <dt class="text-muted">Owner</dt>
            <dd>{{ inspectedSource.owner }}</dd>
          </div>
          <div>
            <dt class="text-muted">Index state</dt>
            <dd>
              <UiBadge
                :tone="signalTone[inspectedSource.state]"
                variant="status"
                >{{ inspectedSource.state }}</UiBadge
              >
            </dd>
          </div>
        </dl>
        <NuxtLink
          class="cds--link"
          :to="`/explore/sources/${inspectedSource.id}`"
          >Open source details</NuxtLink
        >
      </div>
    </UiInspector>
  </div>
</template>
