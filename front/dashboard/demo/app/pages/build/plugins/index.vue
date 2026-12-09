<script setup lang="ts">
import {
  capabilityKinds,
  filterPlugins,
  pluginCatalog,
  pluginStatusLabels,
} from "~/components/plugins/catalog";
import { usePluginSuggestions } from "~/components/plugins/suggestions";

const suggestions = usePluginSuggestions();
const search = ref("");
const kind = ref<"all" | keyof typeof capabilityKinds>("all");
const status = ref<"all" | keyof typeof pluginStatusLabels>("all");
const kinds = [
  { value: "all", label: "All capabilities" },
  { value: "ontology", label: capabilityKinds.ontology },
  { value: "connector", label: capabilityKinds.connector },
  { value: "step", label: capabilityKinds.step },
  { value: "model", label: capabilityKinds.model },
  { value: "mcp", label: capabilityKinds.mcp },
  { value: "skill", label: capabilityKinds.skill },
  { value: "widget", label: capabilityKinds.widget },
  { value: "view", label: capabilityKinds.view },
] as const;
const statuses = [
  { value: "all", label: "All statuses" },
  { value: "deployed", label: pluginStatusLabels.deployed },
  { value: "available", label: pluginStatusLabels.available },
] as const;

const results = computed(() =>
  filterPlugins({
    search: search.value,
    kind: kind.value === "all" ? undefined : kind.value,
    status: status.value === "all" ? undefined : status.value,
  }),
);

const clearFilters = () => {
  search.value = "";
  kind.value = "all";
  status.value = "all";
};
</script>

<template>
  <div class="grid gap-6">
    <UiPageHeader
      eyebrow="Build"
      title="Plugin catalog"
      description="Inspect the plugins and capabilities represented in this demonstration workspace."
    />

    <div class="max-w-2xl">
      <UiSearch
        v-model="search"
        label="Search plugins and capabilities"
        placeholder="Search by name or identifier"
      />
    </div>

    <div
      class="grid items-start gap-4 md:grid-cols-[minmax(12rem,1fr)_minmax(0,3fr)] xl:grid-cols-[14rem_minmax(0,1fr)]"
    >
      <UiCard title="Filters">
        <div class="grid items-end gap-3 sm:grid-cols-2 md:grid-cols-1">
          <UiSelect v-model="kind" label="Capability" :options="kinds" />
          <UiSelect v-model="status" label="Status" :options="statuses" />
          <UiButton
            class="justify-self-start"
            variant="ghost"
            @click="clearFilters"
          >
            Clear filters
          </UiButton>
        </div>
      </UiCard>

      <section class="grid min-w-0 gap-4" aria-labelledby="plugin-list-heading">
        <div class="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="plugin-list-heading" class="ui-heading-section">
            Workspace plugins
          </h2>
          <p class="text-ui-meta text-muted" role="status">
            {{ results.length }} of {{ pluginCatalog.length }} plugins
          </p>
        </div>

        <ul
          v-if="results.length"
          class="grid gap-3 lg:grid-cols-2 xl:grid-cols-3"
        >
          <li
            v-for="plugin in results"
            :key="plugin.id"
            class="cds--tile cds--tile--clickable plugin-tile flex-col items-start text-foreground"
          >
            <span class="plugin-tile-icon" aria-hidden="true" />
            <div>
              <h3 class="text-ui-section font-semibold">
                <NuxtLink
                  :to="`/build/plugins/${plugin.id}`"
                  class="plugin-tile-link"
                >
                  {{ plugin.name }}
                </NuxtLink>
              </h3>
              <p class="text-ui-meta text-muted">{{ plugin.publisher }}</p>
            </div>
            <p class="text-ui text-muted">{{ plugin.description }}</p>
            <div class="mt-auto flex flex-wrap items-center gap-x-3 gap-y-1">
              <UiBadge
                variant="status"
                :tone="plugin.status === 'deployed' ? 'success' : 'neutral'"
              >
                {{ pluginStatusLabels[plugin.status] }}
              </UiBadge>
              <span v-if="suggestions[plugin.id]" class="text-ui-meta"
                >Suggested</span
              >
            </div>
            <div
              class="flex w-full items-center justify-between gap-2 border-t border-border pt-3"
            >
              <span class="text-ui-meta text-muted"
                >{{ plugin.capabilities.length }} capabilities</span
              >
              <span class="plugin-tile-arrow" aria-hidden="true" />
            </div>
          </li>
        </ul>
        <div class="bg-surface" v-else>
          <UiEmptyState
            title="No plugins match"
            description="Try a different name, capability or status."
          />
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.plugin-tile {
  position: relative;
  display: flex;
  gap: var(--ui-space-05);
  height: 100%;
  min-block-size: 15rem;
  border: 1px solid var(--ui-border);
}

.plugin-tile-link::after {
  position: absolute;
  inset: 0;
  content: "";
}

.plugin-tile:has(.plugin-tile-link:focus-visible) {
  outline: 2px solid var(--ui-focus);
  outline-offset: -2px;
}

.plugin-tile-icon,
.plugin-tile-arrow {
  display: inline-block;
  flex: none;
  background: var(--ui-primary-foreground);
  mask-position: center;
  mask-repeat: no-repeat;
  mask-size: contain;
}

.plugin-tile-icon {
  width: 1.5rem;
  height: 1.5rem;
  mask-image: var(--ui-apps-icon);
}

.plugin-tile-arrow {
  width: 1rem;
  height: 1rem;
  mask-image: var(--ui-arrow-right);
}
</style>
